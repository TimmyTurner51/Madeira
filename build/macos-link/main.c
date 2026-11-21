#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
extern void __wine_main(int argc, char *argv[]);
/* Stubbed in the link probe, so absent from its undefined-symbol list. */
void gnutls_perror(int rc) { (void)rc; }
/* Same varargs contract as the launcher's: print, then die. */
void fatal_error(const char *err, ...)
{
    va_list ap; fprintf(stderr, "[fatal_error] ");
    va_start(ap, err); vfprintf(stderr, err, ap); va_end(ap);
    fputc('\n', stderr); fflush(stderr); _Exit(1);
}
int main(int argc, char *argv[]) {
    printf("madeira-macos: engine linked, __wine_main=%p\n", (void *)&__wine_main);
    return 0;
}
