// SPDX-License-Identifier: GPL-3.0-or-later
#define _POSIX_C_SOURCE 200809L
/* Finite hardware-paced acquisition with provisional binary scope updates. */
#include <errno.h>
#include <fcntl.h>
#include <linux/comedi.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

static int number(const char *text, int low, int high) {
    char *end;
    errno = 0;
    long value = strtol(text, &end, 10);
    return errno || end == text || *end || value < low || value > high ? -1 : (int)value;
}

static double monotonic(void) {
    struct timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value)) return -1;
    return value.tv_sec + value.tv_nsec / 1e9;
}

static int write_all(const void *buffer, size_t length) {
    const unsigned char *cursor = buffer;
    while (length) {
        ssize_t n = write(STDOUT_FILENO, cursor, length);
        if (n < 0) { if (errno == EINTR) continue; return -1; }
        if (!n) { errno = EIO; return -1; }
        cursor += n;
        length -= (size_t)n;
    }
    return 0;
}

static int emit_samples(const uint16_t *samples, size_t count) {
    unsigned char encoded[8192];
    while (count) {
        size_t batch = count > sizeof(encoded)/2 ? sizeof(encoded)/2 : count;
        for (size_t i = 0; i < batch; ++i) {
            encoded[2*i] = (unsigned char)samples[i];
            encoded[2*i+1] = (unsigned char)(samples[i] >> 8);
        }
        if (write_all(encoded, batch*2)) return -1;
        samples += batch;
        count -= batch;
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 6 && argc != 7) {
        fprintf(stderr, "usage: %s FIRST_CHANNEL RANGE TOTAL_RATE_HZ SCANS ground|diff [LAST_CHANNEL]\n", argv[0]);
        return 2;
    }
    int channel = number(argv[1], 0, 15), range = number(argv[2], 0, 3);
    int rate = number(argv[3], 100, 100000), count = number(argv[4], 1, 1048576);
    int last = argc == 7 ? number(argv[6], 0, 15) : channel;
    int reference = !strcmp(argv[5], "ground") ? AREF_GROUND :
                    !strcmp(argv[5], "diff") ? AREF_DIFF : -1;
    if (channel < 0 || last < channel || range < 0 || rate < 0 || count < 0 || reference < 0 ||
        (reference == AREF_DIFF && last >= 8)) {
        fprintf(stderr, "invalid settings (rate 100-100000 Hz; differential channels 0-7)\n");
        return 2;
    }
    int channels = last - channel + 1;
    size_t samples = (size_t)count * channels;
    uint16_t *data = calloc(samples, sizeof(*data));
    if (!data) { perror("calloc"); return 1; }
    int fd = open("/dev/comedi0", O_RDWR | O_NONBLOCK);
    if (fd < 0) { perror("open /dev/comedi0"); free(data); return 1; }
    int result = 1;
    struct comedi_devinfo info = {0};
    if (ioctl(fd, COMEDI_DEVINFO, &info) < 0) { perror("COMEDI_DEVINFO"); goto done; }
    if (strcmp(info.board_name, "PC-CARD DAS16/16")) {
        fprintf(stderr, "unexpected Comedi board: %.20s\n", info.board_name); goto done;
    }
    unsigned int chanspec[16];
    for (int i = 0; i < channels; ++i) chanspec[i] = CR_PACK(channel+i, range, reference);
    struct comedi_cmd cmd = {
        .subdev = 0, .start_src = TRIG_NOW, .scan_begin_src = TRIG_FOLLOW,
        .convert_src = TRIG_TIMER, .convert_arg = 1000000000U / (unsigned int)rate,
        .scan_end_src = TRIG_COUNT, .scan_end_arg = (unsigned int)channels,
        .stop_src = TRIG_COUNT, .stop_arg = (unsigned int)count,
        .chanlist = chanspec, .chanlist_len = (unsigned int)channels
    };
    int tested = -1;
    for (int attempt = 0; attempt < 6; ++attempt) {
        tested = ioctl(fd, COMEDI_CMDTEST, &cmd);
        if (tested <= 0) break;
    }
    if (tested) {
        if (tested < 0) perror("COMEDI_CMDTEST");
        else fprintf(stderr, "command validation failed at stage %d\n", tested);
        goto done;
    }
    char header[1024];
    int header_length = snprintf(header, sizeof(header),
        "{\"protocol\":\"dbdrag-racing-paced-v1\",\"samples\":%zu,\"scans\":%d,"
        "\"first_channel\":%d,\"last_channel\":%d,\"range\":%d,\"reference\":\"%s\","
        "\"period_ns\":%u,\"programmed_total_rate_hz\":%.9g,\"per_channel_rate_hz\":%.9g}\n",
        samples, count, channel, last, range, argv[5], cmd.convert_arg,
        1e9/cmd.convert_arg, 1e9/cmd.convert_arg/channels);
    if (header_length < 0 || (size_t)header_length >= sizeof(header) ||
        write_all(header, (size_t)header_length)) { perror("write header"); goto done; }
    double start = monotonic();
    if (start < 0) { perror("clock_gettime"); goto done; }
    if (ioctl(fd, COMEDI_CMD, &cmd) < 0) { perror("COMEDI_CMD"); goto done; }
    size_t bytes = 0, emitted = 0, required = samples * sizeof(*data);
    /* Keep low-rate pressure previews near62.5ms instead of buffering.5s. */
    size_t chunk_scans = rate <= 1024 * channels ? 32 : rate > 20000 ? 2048 : 256;
    size_t chunk_bytes = chunk_scans * channels * sizeof(*data);
    double deadline = start + samples * (cmd.convert_arg / 1e9) * 2 + 2;
    while (bytes < required) {
        double now = monotonic();
        if (now < 0 || now > deadline) {
            fprintf(stderr, "capture timed out (%zu/%zu bytes)\n", bytes, required);
            goto cancel;
        }
        struct pollfd pollfd = { .fd = fd, .events = POLLIN };
        int ready = poll(&pollfd, 1, 100);
        if (ready < 0) { if (errno == EINTR) continue; perror("poll"); goto cancel; }
        if (!ready) continue;
        ssize_t n = read(fd, (char *)data + bytes, required - bytes);
        if (n < 0) {
            if (errno == EINTR || errno == EAGAIN) continue;
            perror("read capture"); goto cancel;
        }
        if (!n) { fprintf(stderr, "capture ended early (%zu/%zu bytes)\n", bytes, required); goto cancel; }
        bytes += (size_t)n;
        while (bytes - emitted >= chunk_bytes) {
            if (emit_samples(data + emitted/2, chunk_bytes/2)) {
                perror("write samples"); goto cancel;
            }
            emitted += chunk_bytes;
        }
    }
    double elapsed = monotonic() - start;
    uint16_t extra;
    ssize_t tail;
    /* Data can become readable just before the end-of-acquisition event. */
    for (;;) {
        tail = read(fd, &extra, sizeof(extra));
        if (tail >= 0 || (errno != EAGAIN && errno != EINTR)) break;
        if (monotonic() > deadline) break;
        struct pollfd completion = { .fd = fd, .events = POLLIN };
        if (poll(&completion, 1, 10) < 0 && errno != EINTR) break;
    }
    if (tail != 0) {
        if (tail < 0) perror("capture completion");
        else fprintf(stderr, "unexpected extra sample\n");
        goto cancel;
    }
    /* Final samples remain provisional until the clean Comedi EOF above. */
    if (emit_samples(data + emitted/2, (required-emitted)/2)) {
        perror("write final samples"); goto cancel;
    }
    if (ioctl(fd, COMEDI_CANCEL, 0) < 0) { perror("COMEDI_CANCEL"); goto done; }
    _Static_assert(sizeof(double) == 8, "Protocol requires IEEE binary64 double");
    unsigned char footer[16] = {'T','L','A','B','D','O','N','E'};
    uint64_t elapsed_bits;
    memcpy(&elapsed_bits, &elapsed, sizeof(elapsed_bits));
    for (unsigned int i = 0; i < 8; ++i)
        footer[8+i] = (unsigned char)(elapsed_bits >> (8*i));
    if (write_all(footer, sizeof(footer))) { perror("write footer"); goto done; }
    result = 0;
    goto done;
cancel:
    if (ioctl(fd, COMEDI_CANCEL, 0) < 0) { perror("COMEDI_CANCEL"); result = 1; }
done:
    close(fd);
    free(data);
    return result;
}
