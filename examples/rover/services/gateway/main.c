#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#define REVISION "v1"

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--exit23")) return 23;
    if (argc != 3) return 2;
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    int length = snprintf(address.sun_path, sizeof(address.sun_path), "%s/socket", argv[2]);
    if (length < 0 || (size_t)length >= sizeof(address.sun_path))
        return 3;
    int endpoint = socket(AF_UNIX, SOCK_STREAM, 0);
    if (endpoint < 0) return 4;
    if (!strcmp(argv[1], "--check")) {
        if (connect(endpoint, (struct sockaddr *)&address, sizeof(address))) return 5;
        FILE *reply = fdopen(endpoint, "r");
        if (!reply) {
            close(endpoint);
            return 6;
        }
        char result[256];
        if (!fgets(result, sizeof(result), reply) || !strchr(result, '\n')) {
            fclose(reply);
            return 6;
        }
        fclose(reply);
        fputs(result, stdout);
        return 0;
    }
    if (strcmp(argv[1], "--serve")) return 7;
    signal(SIGHUP, SIG_IGN);
    signal(SIGPIPE, SIG_IGN);
    if (bind(endpoint, (struct sockaddr *)&address, sizeof(address)) || listen(endpoint, 8)) return 8;
    char path[1024], ready[1024];
    snprintf(path, sizeof(path), "%s/sample", argv[2]);
    snprintf(ready, sizeof(ready), "%s/gateway.ready", argv[2]);
    FILE *marker = fopen(ready, "w");
    if (!marker) return 9;
    fputs("ready\n", marker);
    fclose(marker);
    for (;;) {
        int client = accept(endpoint, NULL, NULL);
        if (client < 0) continue;
        FILE *sample_file = fopen(path, "r");
        unsigned long sample = 0;
        if (sample_file) {
            fscanf(sample_file, "%lu", &sample);
            fclose(sample_file);
        }
        const char *release = strrchr(argv[2], '/');
        dprintf(client, "%s %s %lu\n", REVISION, release ? release + 1 : argv[2], sample);
        close(client);
    }
}
