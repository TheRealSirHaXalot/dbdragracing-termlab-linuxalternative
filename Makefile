# SPDX-License-Identifier: GPL-3.0-or-later
CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra -Werror
.PHONY: all clean
all: tools/paced-capture
tools/paced-capture: tools/paced-capture.c
	$(CC) $(CFLAGS) $< -o $@
clean:
	rm -f tools/paced-capture
