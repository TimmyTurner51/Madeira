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
#include <sys/stat.h>
#include <unistd.h>

extern void __wine_main(int argc, char *argv[]);

/* wineserver's main(), renamed in build/wineserver/build.sh. */
extern int  wineserver_main(int argc, char *argv[]);
extern void wineserver_set_nls_dir(const char *path);
extern void wineserver_log_set_file(const char *path);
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

    fprintf(stderr, "[launcher] wineserver ready, entering __wine_main\n");
    __wine_main(argc - 1, argv + 1);
    fprintf(stderr, "[launcher] __wine_main returned\n");
    return 0;
}
