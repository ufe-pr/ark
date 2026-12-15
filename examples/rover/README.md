# Rover

Rover runs two small services on x86-64 QNX 8.0. Telemetry produces samples, and the gateway reads them and reports the active release and revision. The project builds telemetry with `qcc` and the gateway with Make. Each component declares its build and artifact in its own configuration fragment.

## Connect to a QNX guest

Follow the [hello-world walkthrough](../../README.md#run-the-demo-on-qnx-80) through `ssh-keyscan` and leave its QEMU guest running. In `examples/rover`, create `.qnx/config/local.yaml` with the same SSH port, private key, and known-hosts file. Use absolute paths to the files from the hello-world project.

```yaml
targets:
  qemu:
    connections:
      runtime:
        kind: ssh
        host: 127.0.0.1
        port: 2222
        user: root
        identity_file: /absolute/path/to/hello-demo/build/qemu-key
        known_hosts_file: /absolute/path/to/hello-demo/build/qemu-known-hosts
```

The Rover strategies use batch-mode SSH. If your key has a passphrase, load it into your SSH agent before running them.

## Build, deploy, and check the services

Run these commands from `examples/rover`.

```sh
ark up
ark action list
ark dev
ark do health
```

`ark dev` builds both services, stages them under `/tmp/ark-rover` on the guest, and passes the staged release ID to the activation strategy. Activation checks that both services are ready before switching the active release. If readiness fails, the previous healthy release stays active.

`ark do health` emits a JSON `serving` event with the release ID, gateway revision, and latest telemetry sample. Run it again a few seconds later to see the sample increase. Change `REVISION` in `services/gateway/main.c` and rerun `ark dev` to see a new revision take over.

On macOS, `ark down` stops the build VM while the services keep running in QEMU. To shut down the guest and its services, run `ark do stop` from the hello-world project that booted it.
