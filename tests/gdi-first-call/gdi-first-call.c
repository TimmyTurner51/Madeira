/*
 * gdi-first-call.c -- the smallest guest that reproduces the device's
 * "first GDI object" fault.
 *
 * Why this exists (device, build 41, iPhone 17 Pro): the launch host ran
 *
 *   err:win:get_desktop_window iOS: skipping explorer.exe launch; top_window stays 0
 *   alloc_gdi_handle+0x104   str x19,[x8]   x8 = 0   ->  addr 0x0
 *   bt[0] NtGdiCreateBitmap+0x174
 *
 * i.e. it died creating the FIRST GDI object, in a process that had reached a
 * GDI syscall before gdi_init() ever ran. gdi_shared and next_unused were both
 * NULL, so alloc_gdi_handle's capacity check compared 0 against 0x180000,
 * "passed", and stored through a NULL entry.
 *
 * This program does exactly that, with no window and no dock: create a bitmap,
 * ask for the stock objects, select one into a memory DC, and read a handle back
 * through gdi32's CLIENT-side validation (the path that faulted separately at
 * gdi32+0x335ac). If the lazy initialisation is broken, it dies on the first
 * CreateBitmap; if it works, every step prints and it exits 0.
 *
 * Build: tests/gdi-first-call/build.sh          (aarch64, the session arch)
 * Run:   tools/local/repro-gdi-first.sh         (on the local macOS engine)
 */
#include <windows.h>
#include <stdio.h>

static void step( const char *what, int ok, unsigned long long v )
{
    printf( "[gdi-first] %-34s %s (0x%llx)\n", what, ok ? "OK" : "FAIL", v );
    fflush( stdout );
}

int main( void )
{
    HDC screen, mem;
    HBITMAP bmp, old;
    HGDIOBJ stock_pen, stock_brush, stock_font;
    BITMAP bm;
    int i, created = 0;

    setvbuf( stdout, NULL, _IONBF, 0 );
    printf( "[gdi-first] start\n" );

    /* 1. The exact device call: the first GDI object in the process. This is
     *    the one that faulted at alloc_gdi_handle+0x104. */
    bmp = CreateBitmap( 32, 32, 1, 32, NULL );
    step( "CreateBitmap(32,32,1,32)", bmp != NULL, (unsigned long long)bmp );
    if (!bmp) { printf( "[gdi-first] STOP: no bitmap\n" ); return 1; }

    /* 2. Handle -> type lookup goes through gdi32's client-side table read. */
    step( "GetObjectType(bitmap)", GetObjectType( bmp ) == OBJ_BITMAP,
          (unsigned long long)GetObjectType( bmp ) );

    /* 3. Stock objects are pre-allocated during gdi_init(); asking for them
     *    proves the table (not just one handle) is live. */
    stock_pen   = GetStockObject( BLACK_PEN );
    stock_brush = GetStockObject( WHITE_BRUSH );
    stock_font  = GetStockObject( DEFAULT_GUI_FONT );
    step( "GetStockObject(BLACK_PEN)",   stock_pen   != NULL, (unsigned long long)stock_pen );
    step( "GetStockObject(WHITE_BRUSH)", stock_brush != NULL, (unsigned long long)stock_brush );
    step( "GetStockObject(DEFAULT_FONT)",stock_font  != NULL, (unsigned long long)stock_font );

    /* 4. A real DC + SelectObject is the desktop-window shape. */
    screen = GetDC( NULL );
    step( "GetDC(NULL)", screen != NULL, (unsigned long long)screen );
    mem = CreateCompatibleDC( screen );
    step( "CreateCompatibleDC", mem != NULL, (unsigned long long)mem );

    if (mem)
    {
        old = SelectObject( mem, bmp );
        step( "SelectObject(mem,bitmap)", old != NULL && old != HGDI_ERROR,
              (unsigned long long)old );
        if (old && old != HGDI_ERROR) SelectObject( mem, old );

        step( "SelectObject(mem,stock_pen)",
              SelectObject( mem, stock_pen ) != HGDI_ERROR,
              (unsigned long long)stock_pen );
        DeleteDC( mem );
    }
    if (screen) ReleaseDC( NULL, screen );

    /* 5. Many handles: exercises next_unused advance, which is the pointer that
     *    was NULL. If the bound check is wrong this walks off the table. */
    for (i = 0; i < 200; i++)
    {
        HBITMAP b = CreateBitmap( 4, 4, 1, 1, NULL );
        if (!b) break;
        created++;
        DeleteObject( b );
    }
    step( "200x CreateBitmap/DeleteObject", created == 200, (unsigned long long)created );

    /* 6. Read the bitmap back: proves the handle table entry points at the
     *    object (entry->Object), which is the store that faulted. */
    if (GetObject( bmp, sizeof(bm), &bm ))
        step( "GetObject -> width", bm.bmWidth == 32, (unsigned long long)bm.bmWidth );
    else
        step( "GetObject -> width", 0, 0 );

    DeleteObject( bmp );
    step( "DeleteObject(bitmap)", 1, 0 );

    printf( "[gdi-first] done, created=%d\n", created );
    return 0;
}
