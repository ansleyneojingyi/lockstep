/* STS bus byte stream: TCP (host emulator) or a raw serial device (QNX: /dev/ser2 from devc-serpl011).
 * POSIX only (socket/termios/poll), so it builds on the host and on QNX 8.0 unchanged. */
#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include "plat.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <termios.h>
#include <unistd.h>

static int open_tcp(const char *hostport) {
  char host[128];
  const char *colon = strrchr(hostport, ':');
  if (!colon || (size_t)(colon - hostport) >= sizeof host) { errno = EINVAL; return -1; }
  memcpy(host, hostport, (size_t)(colon - hostport));
  host[colon - hostport] = '\0';
  struct addrinfo hints, *res = NULL;
  memset(&hints, 0, sizeof hints);
  hints.ai_family = AF_INET;
  hints.ai_socktype = SOCK_STREAM;
  if (getaddrinfo(host, colon + 1, &hints, &res) != 0 || !res) { errno = EHOSTUNREACH; return -1; }
  int fd = socket(res->ai_family, res->ai_socktype, res->ai_protocol);
  if (fd < 0) { freeaddrinfo(res); return -1; }
  if (connect(fd, res->ai_addr, res->ai_addrlen) != 0) {
    int e = errno; close(fd); freeaddrinfo(res); errno = e; return -1;
  }
  freeaddrinfo(res);
  int one = 1;
  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
#ifdef SO_NOSIGPIPE
  setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof one);
#endif
  return fd;
}

static int open_serial(const char *path) {
  /* QNX-EVIDENCE:F14 STS bus opened on the QNX serial driver device (devc-ser8250 COM2 on the x86_64 lane / devc-serpl011 on aarch64; raw mode) */
  int fd = open(path, O_RDWR | O_NOCTTY);
  if (fd < 0) return -1;
  struct termios t;
  if (tcgetattr(fd, &t) == 0) {
    cfmakeraw(&t);
    t.c_cflag |= CLOCAL | CREAD;
    t.c_cc[VMIN] = 0;
    t.c_cc[VTIME] = 0;
#ifdef B1000000
    cfsetispeed(&t, B1000000);
    cfsetospeed(&t, B1000000);
#endif
    tcsetattr(fd, TCSANOW, &t);   /* best effort: a virtual UART ignores the baud rate */
  }
  return fd;
}

int ls_bus_open(const char *spec) {
  if (!spec) { errno = EINVAL; return -1; }
  if (strncmp(spec, "tcp:", 4) == 0) return open_tcp(spec + 4);
  return open_serial(spec);
}

int ls_bus_write(int fd, const uint8_t *b, size_t n) {
  size_t off = 0;
  while (off < n) {
    ssize_t w = write(fd, b + off, n - off);
    if (w < 0) { if (errno == EINTR) continue; return -1; }
    off += (size_t)w;
  }
  return 0;
}

int ls_bus_read(int fd, uint8_t *b, size_t cap, int timeout_ms) {
  struct pollfd p = {fd, POLLIN, 0};
  for (;;) {
    int r = poll(&p, 1, timeout_ms);
    if (r < 0) { if (errno == EINTR) continue; return -1; }
    if (r == 0) return 0;
    ssize_t n = read(fd, b, cap);
    if (n < 0) { if (errno == EINTR || errno == EAGAIN) continue; return -1; }
    if (n == 0) { errno = ECONNRESET; return -1; }   /* EOF: emulator went away */
    return (int)n;
  }
}

void ls_bus_drain(int fd) {
  uint8_t junk[512];
  while (ls_bus_read(fd, junk, sizeof junk, 0) > 0) {}
}

void ls_bus_close(int fd) { if (fd >= 0) close(fd); }
