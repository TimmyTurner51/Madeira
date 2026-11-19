// Re-test the claim behind "the 28,416 refusals are normal Mach behaviour".
//
// The doc records that in a FRESH process, VM_FLAGS_FIXED fails at 0x180000000
// (unoccupied) while VM_FLAGS_FIXED|VM_FLAGS_OVERWRITE succeeds there, and reads
// that as "XNU refuses fixed mappings across most of the address space by design".
// If that is true, no allocator change can shorten FH6's hint walk. If it is not
// true -- if a plain FIXED map succeeds at an unoccupied address -- then the
// rejections come from something in our process, and the walk is ours to fix.
//
// Each probe: try FIXED, then report; free only what we mapped. Also try
// OVERWRITE at the same address to reproduce the original contrast.
#include <mach/mach.h>
#include <mach/vm_map.h>
#include <mach/mach_vm.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <sys/sysctl.h>

static const uint64_t kSize = 0x1001000;   /* FH6's 16 MB + 64 KB */

static const char *kr(uint32_t r)
{
    switch (r)
    {
    case KERN_SUCCESS:            return "ok";
    case KERN_INVALID_ADDRESS:    return "KERN_INVALID_ADDRESS(1)";
    case KERN_PROTECTION_FAILURE: return "KERN_PROTECTION_FAILURE(2)";
    case KERN_NO_SPACE:           return "KERN_NO_SPACE(3)";
    case KERN_INVALID_ARGUMENT:   return "KERN_INVALID_ARGUMENT(4)";
    default:                      return "other";
    }
}

static kern_return_t fixed_at(uint64_t addr, int overwrite)
{
    mach_vm_address_t a = addr;
    kern_return_t r = mach_vm_map(mach_task_self(), &a, kSize, 0,
                                  VM_FLAGS_FIXED | (overwrite ? VM_FLAGS_OVERWRITE : 0) | VM_MAKE_TAG(200),
                                  MEMORY_OBJECT_NULL, 0, FALSE, VM_PROT_DEFAULT, VM_PROT_DEFAULT,
                                  VM_INHERIT_NONE);
    if (r == KERN_SUCCESS && a != addr)
    {
        printf("    (note: kernel moved it to 0x%llx despite FIXED)\n", (unsigned long long)a);
        mach_vm_deallocate(mach_task_self(), a, kSize);
        return KERN_FAILURE;
    }
    if (r == KERN_SUCCESS) mach_vm_deallocate(mach_task_self(), addr, kSize);
    return r;
}

int main(void)
{
    int page = 0;
    size_t len = sizeof(page);
    sysctlbyname("hw.pagesize", &page, &len, NULL, 0);
    printf("host page size = %d (0x%x), probing size 0x%llx\n", page, page, (unsigned long long)kSize);

    // The addresses FH6 actually probed, sampled: the first ones (inside our JIT
    // pool on device), the middle of the space, and the one that finally succeeded.
    const uint64_t probes[] = {
        0x14c3c0000ULL, 0x14d3c0000ULL, 0x1583c0000ULL,   // first 16, where FH6 began
        0x180000000ULL, 0x200000000ULL, 0x300000000ULL, 0x600000000ULL,  // the doc's samples
        0x70512c0000ULL, 0x70732e0000ULL,                  // last refusal, then success
        0x110000000ULL, 0x140000000ULL,                    // the doc's two "ok" samples
    };
    int bad = 0;
    for (size_t i = 0; i < sizeof(probes) / sizeof(*probes); i++)
    {
        const uint64_t at = probes[i];
        const kern_return_t plain = fixed_at(at, 0);
        const kern_return_t over = fixed_at(at, 1);
        printf("0x%012llx  FIXED=%-24s FIXED|OVERWRITE=%s\n",
               (unsigned long long)at, kr(plain), kr(over));
        if (plain != KERN_SUCCESS) bad++;
    }
    printf("\n%d of %zu plain fixed maps were refused\n", bad, sizeof(probes) / sizeof(*probes));
    return 0;
}
