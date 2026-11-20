/* macos-launcher.c - start Madeira's engine on macOS arm64 the way the app does.
 *
 * The iOS app runs the wineserver as a thread *inside* the same process and then
 * calls __wine_main in another thread (WineServerBridge.m / WineProcessBridge.m).
 * A guest cannot get past ntdll's server_init_process without that server: the
 * client connects to $WINEPREFIX/.wineserver/server-<display>-<inode>, so if the
 * server thread is not up first the boot dies at connect time.
 *
 * This reproduces that ordering. It is a debugging launcher, not a product: the
 * driver layer (winios_*) is stubbed, so any guest that touches windowing,
 * rendering, audio, media or networking stops at those stubs by construction.
 *
 * Build/run via tools/local/build-macos-engine.sh --run.
 */
#include <errno.h>
#include <fcntl.h>
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

extern void __wine_main(int argc, char *argv[]);

/* wineserver's main(), renamed in build/wineserver/build.sh. */
extern int  wineserver_main(int argc, char *argv[]);
extern void wineserver_set_nls_dir(const char *path);
extern void wineserver_log_set_file(const char *path);
/* Hands a pre-connected client fd to the server's event loop. */
extern void wineserver_inject_client_fd(int fd);
extern int  wineserver_ready;

/* wineserver globals the app sets before calling its main. */
extern int foreground;
extern int debug_level;

volatile int g_wineserver_should_stop = 0;

static volatile int g_server_alive = 0;

/* Wine declares this varargs with a format string and marks it DECLSPEC_NORETURN.
 * The stub generator deliberately skips it: getting the signature wrong (as an
 * int-arg stub does) prints garbage instead of the message that explains the
 * failure, and returning at all turns a fatal error into a clean exit. */
void fatal_error(const char *err, ...)
{
    va_list ap;
    fprintf(stderr, "[fatal_error] ");
    va_start(ap, err);
    vfprintf(stderr, err, ap);
    va_end(ap);
    fputc('\n', stderr);
    fflush(stderr);
    _Exit(1);
}

/* JIT pool: on iOS the app allocates this with the debugger (StikJITHelper.swift)
 * and exports WINE_IOS_JIT_RX / _RW / _SIZE. ntdll's whole executable-memory model
 * is built on that pair: it copies PE code sections into the RX view and writes
 * them through the RW view, and it reserves the first 16 KB page for per-thread
 * TEB-restore trampolines -- the mechanism the Mach/SEGV handlers use to put x18
 * back after the kernel zeroes it and re-execute the faulting instruction.
 *
 * Without those variables this tree reports
 *     [virtual:mprotect_exec] iOS JIT: no pool, cannot make <addr> executable
 * and every trampoline lookup returns NULL (logged as "tramp=0x0"), so the x18
 * repair path cannot resume anything. Measured on this Mac: with no pool the
 * guest faults in ntdll's own copy loop with a TEB-relative pointer (0x3404) that
 * a zeroed x18 produced, and the handler declines because it has nowhere to
 * resume. That is why the pool has to exist here too.
 *
 * macOS does not need the debugger for this, but it does need the *right* kind of
 * memory. MEASURED HERE (child-test.exe): a POSIX shm object mapped PROT_READ |
 * PROT_EXEC comes back NON-executable -- the kernel silently drops EXEC from a
 * file-backed mapping on Apple Silicon, so mmap() succeeds and the range stays
 * RW in maxprot. ntdll's pool probe then reports
 *     [jit-pool] bump-probe ... execable=0 (VIRGIN control)
 * every copied code section is quarantined as poisoned, and the load dies with
 *     [jit-pool] EXHAUSTED (image ...): want=0x14000 bump=0x284000/0x20000000
 * i.e. "exhausted" with 509 MB free. ANONYMOUS memory is executable here (the
 * low image region proves it), so the pool is one anonymous VM range mapped
 * twice with mach_vm_remap: same physical pages, RW at one address and RX at
 * another. Because neither view is ever writable *and* executable at once, no
 * MAP_JIT and no entitlement is involved. ios_jit_rw_base_global and
 * ios_jit_rx_base_global are used only as "same offset in two views", so the
 * distance between them is irrelevant.
 *
 * Size: iOS launches with 128 MB and shrinks to fit. 512 MB is cheap here (it is
 * demand-paged and only touched where used) and leaves room for a big guest.
 */
#define MADEIRA_JIT_POOL_SIZE (512u << 20)

/* Map one anonymous range twice: RW at *rw_out, RX at *rx_out. Same pages. */
static int macos_dual_map(size_t size, void **rw_out, void **rx_out)
{
    mach_vm_address_t rw = (mach_vm_address_t)0x7000000000ULL;
    mach_vm_address_t rx = 0;
    vm_prot_t cur_prot = VM_PROT_NONE, max_prot = VM_PROT_NONE;
    kern_return_t kr;

    kr = mach_vm_allocate(mach_task_self(), &rw, (mach_vm_size_t)size, VM_FLAGS_FIXED);
    if (kr != KERN_SUCCESS)
        kr = mach_vm_allocate(mach_task_self(), &rw, (mach_vm_size_t)size, VM_FLAGS_ANYWHERE);
    if (kr != KERN_SUCCESS) {
        fprintf(stderr, "[launcher] JIT pool: mach_vm_allocate failed (kr=%d)\n", (int)kr);
        return -1;
    }

    /* Alias the same VM object. copy=FALSE shares the pages, so a write through
     * the RW view is visible through the RX view with no flush needed.
     *
     * Place the alias immediately above the RW view, exactly where the old shm
     * layout put it: the guest layout is built around this pool, and an alias
     * placed ANYWHERE landed at 4.1 GB (inside the layerkit span), which made
     * startup die at [cage] intermittently. VM_FLAGS_FIXED fails rather than
     * clobbering something, and we fall back to ANYWHERE only if it is taken. */
    rx = rw + size;
    kr = mach_vm_remap(mach_task_self(), &rx, (mach_vm_size_t)size, 0, VM_FLAGS_FIXED,
                       mach_task_self(), rw, FALSE /* copy */,
                       &cur_prot, &max_prot, VM_INHERIT_NONE);
    if (kr != KERN_SUCCESS) {
        rx = 0;
        kr = mach_vm_remap(mach_task_self(), &rx, (mach_vm_size_t)size, 0, VM_FLAGS_ANYWHERE,
                           mach_task_self(), rw, FALSE /* copy */,
                           &cur_prot, &max_prot, VM_INHERIT_NONE);
    }
    if (kr != KERN_SUCCESS) {
        fprintf(stderr, "[launcher] JIT pool: mach_vm_remap failed (kr=%d)\n", (int)kr);
        mach_vm_deallocate(mach_task_self(), rw, (mach_vm_size_t)size);
        return -1;
    }

    kr = mach_vm_protect(mach_task_self(), rw, (mach_vm_size_t)size, FALSE,
                         VM_PROT_READ | VM_PROT_WRITE);
    if (kr != KERN_SUCCESS) {
        fprintf(stderr, "[launcher] JIT pool: RW protect failed (kr=%d)\n", (int)kr);
        return -1;
    }
    kr = mach_vm_protect(mach_task_self(), rx, (mach_vm_size_t)size, FALSE,
                         VM_PROT_READ | VM_PROT_EXECUTE);
    if (kr != KERN_SUCCESS) {
        fprintf(stderr, "[launcher] JIT pool: RX protect failed (kr=%d)\n", (int)kr);
        return -1;
    }

    *rw_out = (void *)(uintptr_t)rw;
    *rx_out = (void *)(uintptr_t)rx;
    return 0;
}

static void macos_setup_jit_pool(void)
{
    const char *have = getenv("WINE_IOS_JIT_RX");
    if (have && *have) {
        fprintf(stderr, "[launcher] JIT pool supplied by environment\n");
        return;
    }

    size_t size = MADEIRA_JIT_POOL_SIZE;
    void *rw = NULL, *rx = NULL;

    if (macos_dual_map(size, &rw, &rx) != 0) {
        fprintf(stderr, "[launcher] JIT pool: unavailable, x18 repair will be degraded\n");
        return;
    }
    fprintf(stderr, "[launcher] JIT pool: RW=%p RX=%p size=0x%zx (anonymous dual map, RX really exec)\n",
            rw, rx, size);

    /* ntdll indexes this region with 32-bit-ish arithmetic and treats anything
     * below 4 GB as "not ours"; refuse rather than hand it a bad pool. */
    if ((uintptr_t)rx < 0x100000000ULL || (uintptr_t)rw < 0x100000000ULL) {
        fprintf(stderr, "[launcher] JIT pool: views landed too low (rx=%p rw=%p)\n", rx, rw);
        mach_vm_deallocate(mach_task_self(), (mach_vm_address_t)(uintptr_t)rx, (mach_vm_size_t)size);
        mach_vm_deallocate(mach_task_self(), (mach_vm_address_t)(uintptr_t)rw, (mach_vm_size_t)size);
        return;
    }

    char b[32];
    snprintf(b, sizeof b, "%lx", (unsigned long)(uintptr_t)rx);
    setenv("WINE_IOS_JIT_RX", b, 1);
    snprintf(b, sizeof b, "%lx", (unsigned long)(uintptr_t)rw);
    setenv("WINE_IOS_JIT_RW", b, 1);
    snprintf(b, sizeof b, "%lx", (unsigned long)size);
    setenv("WINE_IOS_JIT_SIZE", b, 1);
}

static void *server_thread(void *arg)
{
    (void)arg;
    char *argv[] = { "wineserver", "--foreground", NULL };
    g_server_alive = 1;
    fprintf(stderr, "[launcher] calling wineserver_main\n");
    int ret = wineserver_main(2, argv);
    fprintf(stderr, "[launcher] wineserver_main returned %d\n", ret);
    g_server_alive = 0;
    return NULL;
}

int main(int argc, char *argv[])
{
    const char *prefix = getenv("WINEPREFIX");
    if (!prefix || !*prefix) {
        fprintf(stderr, "[launcher] WINEPREFIX is required\n");
        return 2;
    }
    mkdir(prefix, 0755);

    macos_setup_jit_pool();

    /* The nls data is not baked into the unix side; both the server and the
     * client look for it under an explicit directory. */
    const char *nls = getenv("MADEIRA_NLS_DIR");
    if (!nls) nls = "./nls";
    wineserver_set_nls_dir(nls);
    setenv("WINE_NLS_DIR", nls, 1);

    pthread_t tid;
    if (pthread_create(&tid, NULL, server_thread, NULL) != 0) {
        fprintf(stderr, "[launcher] cannot create wineserver thread: %s\n",
                strerror(errno));
        return 2;
    }

    /* Wait for the server to publish readiness rather than racing it: the client
     * only gets one shot at connecting.
     */
    for (int i = 0; i < 2000 && !__atomic_load_n(&wineserver_ready, __ATOMIC_ACQUIRE); i++)
        usleep(1000);
    if (!__atomic_load_n(&wineserver_ready, __ATOMIC_ACQUIRE))
        fprintf(stderr, "[launcher] warnings: wineserver_ready never set; continuing\n");

    /* Hand the client a socketpair instead of letting it connect(). The iOS server
     * loop never calls accept(): its poll is the iOS workaround that synthesises
     * events for AF_UNIX sockets, so a real connect() stays unaccepted forever and
     * the client blocks in wine_server_receive_fd -- which is exactly the
     * "CONNECTED ... waiting for request_fd" stall with "0 rung threads/s".
     * The app therefore creates the pair itself (WineProcessBridge.m): pair[0] is
     * injected into the server's event loop, pair[1] is handed to ntdll through
     * WINESERVERSOCKET, which makes server_init_process() skip server_connect().
     */
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == -1) {
        fprintf(stderr, "[launcher] socketpair failed: %s\n", strerror(errno));
        return 2;
    }
    char fd_str[16];
    snprintf(fd_str, sizeof(fd_str), "%d", pair[1]);
    setenv("WINESERVERSOCKET", fd_str, 1);
    if (getenv("WINE_IOS_FD_SOCKET"))
        fprintf(stderr, "[launcher] note: WINE_IOS_FD_SOCKET also set; WINESERVERSOCKET wins\n");
    fprintf(stderr, "[launcher] socketpair server_fd=%d client_fd=%d\n", pair[0], pair[1]);
    wineserver_inject_client_fd(pair[0]);

    fprintf(stderr, "[launcher] wineserver ready, entering __wine_main\n");

    /* Wine's loader expects argv[0] to be its own name and argv[1] the program,
     * the same layout the app builds in WineProcessBridge.m ("wine" first). Passing
     * the program as argv[0] makes the loader try to open it as a path.
     */
    {
        char **wargv = calloc((size_t)argc + 2, sizeof(char *));
        if (!wargv) { fprintf(stderr, "[launcher] out of memory\n"); return 2; }
        int wargc = 0;
        wargv[wargc++] = "wine";
        for (int i = 1; i < argc; i++) wargv[wargc++] = argv[i];
        wargv[wargc] = NULL;
        if (wargc < 2)
            fprintf(stderr, "[launcher] no program argument; trying anyway\n");
        __wine_main(wargc, wargv);
    }
    fprintf(stderr, "[launcher] __wine_main returned\n");
    return 0;
}
