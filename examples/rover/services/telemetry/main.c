#include <signal.h>
#include <stdio.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    signal(SIGHUP, SIG_IGN);
    char path[1024], temporary[1024], ready[1024];
    snprintf(path, sizeof(path), "%s/sample", argv[1]);
    snprintf(temporary, sizeof(temporary), "%s/sample.tmp", argv[1]);
    snprintf(ready, sizeof(ready), "%s/telemetry.ready", argv[1]);
    sleep(2);
    for (unsigned long sample = 1;; ++sample) {
        FILE *stream = fopen(temporary, "w");
        if (!stream) return 3;
        fprintf(stream, "%lu\n", sample);
        if (fclose(stream) || rename(temporary, path)) return 4;
        if (sample == 1) {
            stream = fopen(ready, "w");
            if (!stream) return 5;
            fputs("ready\n", stream);
            fclose(stream);
        }
        sleep(1);
    }
}
