#include <bpf/bpf.h>
#include <bpf/libbpf.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

#include "counters.h"

#define SNAPSHOT "/run/netcenter-accounting/rates"
#define TEMP SNAPSHOT ".new"

struct sample {
    __u64 id;
    struct counters bytes;
};

static struct sample buffers[2][MAX_CGROUPS];
static __u64 keys[MAX_CGROUPS];
static struct counters values[MAX_CGROUPS];

static int compare(const void *left, const void *right)
{
    const struct sample *a = left, *b = right;
    return (a->id > b->id) - (a->id < b->id);
}

static int read_counters(int fd, struct sample *samples)
{
    __u64 cursor;
    __u32 count = MAX_CGROUPS;
    const int result = bpf_map_lookup_batch(fd, NULL, &cursor, keys, values, &count, NULL);
    if (result && errno != ENOENT)
        return -1;

    for (__u32 i = 0; i < count; ++i)
        samples[i] = (struct sample){keys[i], values[i]};
    qsort(samples, count, sizeof(*samples), compare);
    return count;
}

static double byte_rate(__u64 current, __u64 previous, double seconds)
{
    return current >= previous ? (current - previous) / seconds : 0;
}

static int publish(const struct sample *samples, int count, const struct sample *previous,
                   int previous_count, double now, double elapsed)
{
    FILE *stream = fopen(TEMP, "we");
    if (!stream)
        return -1;

    fprintf(stream, "1\t%.3f\t%s\n", now, elapsed > 0 ? "ready" : "sampling");
    for (int i = 0, j = 0; elapsed > 0 && i < count; ++i) {
        const struct sample *sample = &samples[i];
        while (j < previous_count && previous[j].id < sample->id)
            ++j;
        struct counters before = j < previous_count && previous[j].id == sample->id
            ? previous[j].bytes : (struct counters){};
        fprintf(stream, "%llu\t%.0f\t%.0f\n", sample->id,
                byte_rate(sample->bytes.rx, before.rx, elapsed),
                byte_rate(sample->bytes.tx, before.tx, elapsed));
    }

    int failed = ferror(stream);
    if (fclose(stream) != 0 || failed)
        return -1;
    return rename(TEMP, SNAPSHOT);
}

static int collect(int fd)
{
    int previous_count = 0;
    double previous_time = 0;
    unsigned active = 0;
    for (;;) {
        int count = read_counters(fd, buffers[active]);
        struct timespec stamp;
        if (count < 0 || clock_gettime(CLOCK_BOOTTIME, &stamp) != 0)
            return -1;

        double now = stamp.tv_sec + stamp.tv_nsec / 1e9;
        double elapsed = now - previous_time;
        if (previous_time == 0 || elapsed <= 0 || elapsed > 5)
            elapsed = 0;
        if (publish(buffers[active], count, buffers[active ^ 1], previous_count, now, elapsed))
            return -1;
        previous_count = count;
        previous_time = now;
        active ^= 1;
        sleep(1);
    }
}

int main(int argc, char **argv)
{
    if (argc != 2)
        return EXIT_FAILURE;

    int cgroup = open("/sys/fs/cgroup", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (cgroup < 0) {
        perror("open cgroup hierarchy");
        return EXIT_FAILURE;
    }

    int status = EXIT_FAILURE;
    struct bpf_link *rx = NULL, *tx = NULL;
    struct bpf_object *obj = bpf_object__open_file(argv[1], NULL);
    if (!obj || bpf_object__load(obj))
        goto close;

    struct bpf_program *ingress = bpf_object__find_program_by_name(obj, "netcenter_rx");
    struct bpf_program *egress = bpf_object__find_program_by_name(obj, "netcenter_tx");
    if (!ingress || !egress)
        goto close;

    rx = bpf_program__attach_cgroup(ingress, cgroup);
    tx = bpf_program__attach_cgroup(egress, cgroup);
    if (!rx || !tx)
        goto close;

    if (collect(bpf_object__find_map_fd_by_name(obj, "totals")) < 0)
        perror("sample network accounting");
    else
        status = EXIT_SUCCESS;

close:
    bpf_link__destroy(tx);
    bpf_link__destroy(rx);
    bpf_object__close(obj);
    close(cgroup);
    return status;
}
