gateway:
	@mkdir -p "$(dir $(QNX_OUTPUT))"
	$(CC) $(TARGET_ARCH) services/gateway/main.c -o "$(QNX_OUTPUT)" -lsocket
.PHONY: gateway
