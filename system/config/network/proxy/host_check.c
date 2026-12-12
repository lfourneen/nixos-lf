/* One fixed observation per connection. Match the single-use Python
 * checkers' exit codes: 0 verified, 1 mismatch, 2 unavailable. */
#define _GNU_SOURCE
#include <poll.h>
#include <string.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>

int main(int argc, char **argv) {
    unsigned char request[17], reply[18];
    if (argc == 2 && !strcmp(argv[1], "--tun"))
        request[0] = 'T';
    else if (argc == 2 && !strcmp(argv[1], "core"))
        request[0] = 'L';
    else if (argc == 3 && !strcmp(argv[1], "core") && !strcmp(argv[2], "real-dns"))
        request[0] = 'D';
    else
        return 1;

    const struct sockaddr_un address = {.sun_family = AF_UNIX, .sun_path = CHECK_SOCKET};
    struct stat before, after;
    if (lstat(address.sun_path, &before) < 0)
        return 2;
    if (!S_ISSOCK(before.st_mode) || before.st_uid != 0 || (before.st_mode & 077))
        return 1;
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0 || connect(fd, (const struct sockaddr *)&address, sizeof(address)) < 0)
        return 2;
    struct ucred peer;
    socklen_t size = sizeof(peer);
    if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &size) || size != sizeof(peer) || peer.uid != 0)
        return 1;
    if (getrandom(request + 1, 16, GRND_NONBLOCK) != 16 ||
        send(fd, request, sizeof(request), MSG_NOSIGNAL) != sizeof(request))
        return 2;

    struct pollfd waiting = {.fd = fd, .events = POLLIN};
    if (poll(&waiting, 1, request[0] == 'T' ? 2000 : 4250) != 1 ||
        recv(fd, reply, sizeof(reply), MSG_TRUNC) != sizeof(reply) ||
        memcmp(request, reply, sizeof(request)) || reply[17] > 2 ||
        lstat(address.sun_path, &after) || before.st_dev != after.st_dev || before.st_ino != after.st_ino)
        return 2;
    return reply[17];
}
