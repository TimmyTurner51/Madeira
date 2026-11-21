/* Try to enter the engine for real. Expect this to fail somewhere informative,
 * not to run a guest: no prefix, no builtin DLL farm, no loader path. */
#include <stdio.h>
#include <stdlib.h>
extern void __wine_main(int argc, char *argv[]);
void gnutls_perror(int rc) { (void)rc; }
int main(int argc, char *argv[]) {
    setenv("WINEPREFIX", "/tmp/macwine-prefix", 1);
    setenv("WINEDEBUG", "err+all,fixme-all", 1);
    setenv("WINEDLLOVERRIDES", "mscoree,mshtml=", 1);
    char *wargv[] = { "wine", "cmd", "/c", "echo", "hello-from-macos", NULL };
    fprintf(stderr, "[trial] entering __wine_main with %s\n", wargv[0]);
    __wine_main(5, wargv);
    fprintf(stderr, "[trial] __wine_main returned\n");
    return 0;
}
