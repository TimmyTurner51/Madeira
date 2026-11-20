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
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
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
