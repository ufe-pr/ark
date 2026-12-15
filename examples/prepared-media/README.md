# Stage an IFS to prepared FAT media

Build an IFS for the target BSP with the QNX SDK and place it at `output/ifs.bin` in this project. Set `resources.boot-volume.mount` in the local config to the absolute path of the mounted FAT volume.

```yaml
# .qnx/config/local.yaml
resources:
  boot-volume: {mount: /Volumes/QNXSTAGE}
```

```sh
ark action list --target x86-media
ark do stage --target x86-media
```

The strategy checks the target's BSP declaration, inspects the IFS with `dumpifs`, and replaces the named file on the mounted volume. Choose the IFS built for that BSP. This action performs a file copy within a prepared filesystem. Unmount the volume normally after staging.
