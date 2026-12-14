# Commissioning checks

Open **Tools → Run Tests…**. Run a single check, a category or **Run all safe tests**. Expand a test to read the observation. The window shows elapsed duration and the Eastern time of execution. **Cancel** or closing the window stops the batch. The GS writes results to the connected session’s `events.jsonl` and `console.log`.

Read-only remote checks always observe the Jetson’s field domain, including while the Simulation tab is open. Keep the robot immobilized during initial commissioning. These checks read data and query services. They issue no base motion, manipulation, E-stop release, session-start or radio configuration commands.

| Category | Evidence for a pass |
| --- | --- |
| Ground station | The installed CDR codec round-trips a command; a compressed test journal reopens with the right timestamped record; the field supervisor answers a unique radio request. |
| Jetson and network | Available RAM and workspace free space each exceed or equal the 256 MiB diagnostic floor. The Jetson receives an ICMP reply from the configured router address. |
| Lynx and localization | New stamped battery and odometry are valid, the E-stop input reports its actual state, GNSS health is true and the live map-to-base transform is finite and fresh. The RTK map alignment check takes a screened fix from the onboard receiver monitor, checks the FromLL→ToLL horizontal round trip (≤0.05 m) and compares the projected XY with the antenna TF at the same capture stamp (≤0.25 m). Use a stationary antenna for initial commissioning. Absolute accuracy still needs a surveyed reference. An engaged E-stop passes the **input** check and still inhibits driving. |
| Camera and perception | The onboard camera produces a synchronized rectified BGR8 image, XYZ image with a finite forward sample, and valid intrinsics. The FSM independently receives a fresh completed inference. An empty inference is valid. |
| Mission and manipulation | The FSM reports a recognized state and unique queue IDs, the guard publishes a fresh planar command, Nav2 answers the lifecycle activity query, all six UR joints report finite positions and the cleaning action returns the expected unknown status for an unissued goal ID. |

**Hardware Unavailable** means no fresh field sample or endpoint arrived, or the radio could not reach the Jetson. Check power, the driver, namespace and network. **Failed** means data were invalid, a health input reported a fault, the link dropped mid-check, or the paired supervisor failed to return a result. **Skipped** covers cancellation and an unconfigured optional router check. A software publisher on the field domain can satisfy a telemetry check. Check the actual publishing driver during hardware commissioning.

Set `FIELD_ROUTER_IP` to the deployed RUTX50 LAN IPv4 address in the Jetson service environment. If the UR joint state broadcaster is namespaced, set `FIELD_ARM_JOINT_TOPIC` to its topic. Face the ZED toward textured material in operating range for the depth check. Select the production field profile for Lynx E-stop verification.

The supervisor allows one outstanding check. Each sensor check has four seconds to obtain a fresh sample. The GS allows ten seconds for the request and reply. The camera check inspects samples onboard and retains only frame identifiers and dimensions. The reply includes a short result in the existing status frame; images and joint streams stay onboard. An older supervisor that ignores the request times out.

## Software regression

On Linux with `socat`, a built Jazzy UGV checkout and the GS virtual environment:

```bash
bash tests/bench.sh /path/to/RavenStrike-UGV diagnostics
```

This bench runs the actual GS, serial bridge protocol, ROS gateway and field supervisor in a loopback namespace. Its paired virtual serial ports have hardware flow control disabled. It checks valid desktop and Jetson results alongside explicit unavailability on an empty field domain. A second phase injects healthy and faulty ROS telemetry and exercises the same path. Physical RF, router, ZED, UR and Lynx commissioning require their respective devices.

For interpretation of the source interfaces, see the [Stereolabs depth API](https://docs.stereolabs.com/docs/development/zed-sdk/modules/depth-sensing/using-the-api), [robot_localization GNSS integration](https://github.com/cra-ros-pkg/robot_localization/blob/rolling-devel/doc/integrating_gps.rst) and the [Universal Robots ROS 2 driver](https://github.com/UniversalRobots/Universal_Robots_ROS2_Driver/tree/3.9.0).


## On-board LEDs

Park the Lynx, select **Field**, and open **Tools → Run Tests → On-board LEDs · factory patterns**. Click **Play** on a single row. No category or batch button plays an animation. The supervisor requires standby, idle state, a live lease and fresh stationary odometry.

| Pattern | Duration | What to look for |
| --- | --- | --- |
| Left sweep | 6 s | Factory left indicator on both left segments |
| Right sweep | 6 s | Factory right indicator on both right segments |
| Goal achieved | 4 s | Factory success animation on the front and rear |
| Goal failed | 4 s | Factory failure animation on the front and rear |

These previews use the existing Lynx lights service. They leave mission state, brightness and controller configuration unchanged. **Accepted** confirms that the controller accepted a request. Verify the pixels by eye. The controller can queue effects behind other alerts. Cancel stops waiting for a reply. A dispatched one-shot can finish after the window closes.

Run `bash tests/bench.sh /path/to/ugv-health-preview led` on Linux to test the GS, radio framing and ROS request with an isolated fake controller.

## LiDAR

Open **Tools → Hardware Setup → LiDAR** or use the LiDAR button in Subsystem health. A compatible Jetson sends the latest Pico input with field status, about once a second. USB rate covers the last two seconds. Counts and flag changes accumulate on the Jetson since USB connection. A brief change between radio updates can increment the counter even when the displayed value stays the same.

**Reporting · Pico USB** confirms fresh Boolean messages. An unpowered scanner can produce False. Check scanner power, field coverage and polarity independently. Spatial scan still refers to the separate ROS scan stream.

**Teach field** can overwrite the current field. Before confirming, immobilize Lynx, preserve the configuration and verify power, wiring and the intended contour locally. Use Field mode with the Jetson in standby and no job or test running. The Pico pauses input for 30 seconds. Closing the tool cannot cancel teaching. TEACH_OK and TEACH_DONE come from the Pico. Verify the resulting field at the scanner before use. If a reply is missing, check locally before trying again.
