#ifndef NETCENTER_COUNTERS_H
#define NETCENTER_COUNTERS_H

#include <linux/types.h>

#define MAX_CGROUPS 8192

struct counters {
    __u64 rx;
    __u64 tx;
};

#endif
