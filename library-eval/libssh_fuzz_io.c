/* Supply the private libssh write helper for the upstream public-key target. */
#include <errno.h>
#include <unistd.h>

ssize_t ssh_writen(int fd, const void *buffer, size_t length)
{
    const unsigned char *bytes = buffer;
    size_t written = 0;
    while (written < length) {
        ssize_t count = write(fd, bytes + written, length - written);
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0)
            return -1;
        written += count;
    }
    return (ssize_t)written;
}
