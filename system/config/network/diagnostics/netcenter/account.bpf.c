#include <linux/bpf.h>
#include <bpf/bpf_helpers.h>
#include "counters.h"

struct {
    __uint(type, BPF_MAP_TYPE_LRU_HASH);
    __uint(max_entries, MAX_CGROUPS);
    __type(key, __u64);
    __type(value, struct counters);
} totals SEC(".maps");

static __always_inline int account(struct __sk_buff *skb, int ingress)
{
    __u64 id = bpf_skb_cgroup_id(skb);
    if (!id)
        return 1;

    struct counters *value = bpf_map_lookup_elem(&totals, &id);
    if (!value) {
        struct counters zero = {};
        bpf_map_update_elem(&totals, &id, &zero, BPF_NOEXIST);
        value = bpf_map_lookup_elem(&totals, &id);
    }
    if (value) {
        if (ingress)
            __sync_fetch_and_add(&value->rx, skb->len);
        else
            __sync_fetch_and_add(&value->tx, skb->len);
    }
    return 1;
}

SEC("cgroup_skb/ingress")
int netcenter_rx(struct __sk_buff *skb)
{
    return account(skb, 1);
}

SEC("cgroup_skb/egress")
int netcenter_tx(struct __sk_buff *skb)
{
    return account(skb, 0);
}

char LICENSE[] SEC("license") = "GPL";
