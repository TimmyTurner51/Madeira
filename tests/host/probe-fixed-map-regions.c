// What is at the addresses where a plain VM_FLAGS_FIXED map is refused?
//
// tests/host/probe-fixed-map.c shows the refusals are NOT spread across the whole
// address space: 0x180000000, 0x200000000, 0x300000000 and 0x600000000 refuse a
// plain fixed map in a fresh process, while 0x14c3c0000 (inside FH6's probe band),
// 0x70512c0000 and 0x70732e0000 accept one. So "XNU refuses most of the space by
// design" is the wrong reading. Either something is mapped in the refusing bands,
// or there is a narrower rule.
//
// mach_vm_region reports what XNU believes is there. A range that reports
// VM_REGION_BASIC_INFO with protection NONE and a "shared region"/"guard" shape is
// still OCCUPIED from vm_map's point of view -- which is exactly the state ml814
// found: VirtualQuery said MEM_FREE while the map refused to place anything.
#include <mach/mach.h>
#include <mach/vm_map.h>
#include <mach/mach_vm.h>
#include <mach/vm_region.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>

static const char *kr(uint32_t r)
{
    switch (r)
    {
    case KERN_SUCCESS:          return "ok";
    case KERN_INVALID_ADDRESS:  return "KERN_INVALID_ADDRESS";
    case KERN_PROTECTION_FAILURE: return "KERN_PROTECTION_FAILURE";
    case KERN_NO_SPACE:         return "KERN_NO_SPACE";
    case KERN_INVALID_ARGUMENT: return "KERN_INVALID_ARGUMENT";
    default:                    return "other";
    }
}

static const char *user_tag(vm_map_read_t task, mach_vm_address_t addr)
{
    static char buf[64];
    mach_vm_size_t size = 0;
    vm_region_submap_info_data_64_t info;
    mach_msg_type_number_t count = VM_REGION_SUBMAP_INFO_COUNT_64;
    natural_t depth = 0;
    buf[0] = 0;
    if (mach_vm_region_recurse(task, &addr, &size, &depth, (vm_region_recurse_info_t)&info, &count) != KERN_SUCCESS)
        return "?";
    /* The 64-bit tag field is vm_region_submap_info_64's user_tag. */
    snprintf(buf, sizeof buf, "tag=%u prot=%d/%d share=%u resident=%llu",
             (unsigned)info.user_tag, (int)info.protection, (int)info.max_protection,
             (unsigned)info.share_mode, (unsigned long long)info.pages_resident * 16384ULL);
    return buf;
}

int main(void)
{
    const uint64_t probes[] = {
        0x180000000ULL, 0x200000000ULL, 0x300000000ULL, 0x600000000ULL,
        0x14c3c0000ULL, 0x70512c0000ULL,
    };
    for (size_t i = 0; i < sizeof(probes) / sizeof(*probes); i++)
    {
        mach_vm_address_t addr = probes[i];
        mach_vm_size_t size = 0;
        vm_region_basic_info_data_64_t info;
        mach_msg_type_number_t count = VM_REGION_BASIC_INFO_COUNT_64;
        mach_port_t object = MACH_PORT_NULL;
        kern_return_t r = mach_vm_region(mach_task_self(), &addr, &size, VM_REGION_BASIC_INFO_64,
                                         (vm_region_info_t)&info, &count, &object);
        printf("0x%012llx: ", (unsigned long long)probes[i]);
        if (r != KERN_SUCCESS)
        {
            printf("mach_vm_region=%s  -> NO REGION: genuinely unmapped\n", kr(r));
            continue;
        }
        /* addr was advanced to the region's start. */
        printf("region [0x%llx,0x%llx) %s  %s\n",
               (unsigned long long)addr, (unsigned long long)(addr + size),
               info.protection == VM_PROT_NONE ? "PROT_NONE" : "protected",
               user_tag(mach_task_self(), addr));
    }
    return 0;
}
