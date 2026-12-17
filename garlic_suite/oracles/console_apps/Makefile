CC ?= gcc
CFLAGS_C99 ?= -std=c99 -O2 -Wall -Wextra -Werror -Wpedantic
CFLAGS_C11 ?= -std=gnu11 -O2 -Wall -Wextra -Werror -Wpedantic

.PHONY: all core-lib http-oracle console-10 host-sim clean

all: core-lib http-oracle console-10 host-sim

core-lib:
	$(CC) $(CFLAGS_C99) -shared -fPIC pc_oracle_core.c -o libpc_oracle_core.so -lm

http-oracle:
	$(CC) $(CFLAGS_C11) pc_oracle_http.c -o pc_oracle_http -lm
	./pc_oracle_http --self-test

console-10:
	$(CC) $(CFLAGS_C99) multi_console_oracles.c expand_endpoints.c -o multi_console_oracles -lm
	./multi_console_oracles

host-sim:
	$(CC) $(CFLAGS_C99) -DEXPAND_HOST_SIM=1 expand_endpoints.c -o expand_host_sim -lm
	./expand_host_sim

clean:
	rm -f libpc_oracle_core.so pc_oracle_http multi_console_oracles expand_host_sim pc_oracle_tiny
