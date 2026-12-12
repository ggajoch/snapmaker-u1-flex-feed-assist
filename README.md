# snapmaker-u1-flex-feed-assist

Klipper extra for the Snapmaker U1. During a print it unwinds TPE and TPU spools with the side feeder motor.

Without it, the toolhead extruder pulls soft filament off the spool through the feeder and the 650 mm tube. Spool drag stretches soft TPE, the feeder odometer falls behind the extrusion, and the U1 pauses with "filament tangled". The assist pushes the filament with the feeder motor every few millimetres of extrusion. After each push it releases the feeder drive wheel, so the extruder pulls only slack from the tube.

## Requirements

- Snapmaker U1 with [paxx12 Extended firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware). Tested on 2.0.0-paxx12-24.
- SSH access as root, see [SSH Access](https://snapmakeru1-extended-firmware.pages.dev/ssh_access) in the paxx12 docs.
- Filament loaded through the side feeder, with a material type that contains `TPE` or `TPU`.

## Install

1. Enable SSH on the printer screen: Settings > Maintenance > Root Access.
2. Log in: `ssh root@<printer-ip>`. The paxx12 default password is `snapmaker`.
3. Run the installer:
   ```sh
   curl -fsSL https://raw.githubusercontent.com/ggajoch/snapmaker-u1-flex-feed-assist/main/install.sh | sh
   ```
4. Run `RESTART` in Fluidd or Mainsail.
5. Run `FLEX_FEED_ASSIST` in the console. It answers `flex_feed_assist: enabled=1 printing=0 ...`.

The installer puts the files in `config/extended/flex_feed_assist/` and `config/extended/klipper/flex_feed_assist_include.cfg`. It links the module into `/home/lava/klipper/klippy/extras/` and creates `/oem/.debug`, which keeps the links over reboots.

A firmware update removes the links. Klipper then starts without the assist. A print with TPE or TPU shows `flex_feed_assist not loaded` at its start. Run the installer again to restore the links. It keeps your `flex_feed_assist.cfg`.

## Use

The assist starts by itself with every print and works on any toolhead whose material type contains `TPE` or `TPU`.

| Command | Effect |
|---|---|
| `FLEX_FEED_ASSIST` | Prints the state and the push count |
| `FLEX_FEED_ASSIST ENABLE=0` | Turns the assist off until the end of the current print |
| `FLEX_FEED_ASSIST EVERY=4 VALUE=0.6 TIME=0.2` | Changes the settings until the next Klipper restart |

The status object `printer.flex_feed_assist` has the fields `enabled`, `printing`, `pushes`, `neutral_fails`, `every`, `value` and `time`.

## Settings

Edit `config/extended/flex_feed_assist/flex_feed_assist.cfg`, then run `RESTART`.

| Setting | Default | Meaning |
|---|---|---|
| `every` | 4 | mm of extrusion between pushes |
| `value` | 0.6 | push PWM duty, 0..1 |
| `time` | 0.2 | push length, s |
| `enable` | True | state at the start of every print |

## Push cycle

1. The module checks the extruder position of every TPE or TPU toolhead every 0.25 s.
2. After `every` mm of extrusion it runs the feeder motor in the push direction for `time` s at `value`, through Snapmaker's `FeedMotor.run_one_cycle`.
3. It waits 0.105 s, then sends a 40 ms pulse in the opposite direction. The pulse swings the feeder gear away and releases the drive wheel. Stock `_hang_neutral` sends the same pulse after every load.
4. The release counts as done when the motor tachometer rises by more than 5 counts. Otherwise the module tries once more and adds 1 to `neutral_fails`.

The cycle runs in the module's own Klipper reactor timer, so the G-code queue keeps moving. In a simulation with Klipper's `reactor.py` and Snapmaker's `FeedMotor`, the longest gap between G-code lines was 0.017 s. The same push sent from a G-code macro stopped the queue for 0.326 s.

The module starts on `print_stats:start`, which Klipper sends before the first line of the file and after every resume. It pushes during the purge line and the first layer. It stops on pause, cancel and print end, and a push in progress still ends with the release pulse.

The module leaves a toolhead alone while stock feeder code uses its motor or while flow calibration runs. It also skips a channel whose state is other than `load_finish` or whose auto mode is off. Extrusion during these periods does not earn a push.

## Test results

Hardware: Snapmaker U1, eSUN TPE 83A on T1, 2026-12-11 and 2026-12-12. The push capacity tests ran with a cold nozzle, the extrusion tests at 230 °C.

| Test | Result |
|---|---|
| Release pulse, 3 pulses | Motor tachometer +25 to +28 counts per pulse, odometer unchanged |
| Push capacity, cold nozzle, VALUE 0.3, 5 pushes of 0.2 s | About 10 mm into the tube, filament straight |
| Push capacity, VALUE 0.6 | 44 mm into the tube, motor stalls from the 3rd push, filament straight, 5.5 mm springs back after release |
| Push capacity, VALUE 0.8 | About 45 mm in 2 pushes, a few meanders in the filament, no fold |
| No spool drag (spool unwound by hand), 100 mm extrusion, no assist | Odometer counts per 20 mm: 4, 6, 7, 6, 6 |
| Spool drag, 100 mm extrusion, no assist | Spool turns in jerks. Odometer counts per 20 mm: 1, 1, 10, 8, 5 |
| Spool drag, 100 mm extrusion, assist 0.6 / 0.2 s every 4 mm | Feeder turns the spool on every push, filament meanders in the tube on a push and springs back on release |
| 3DBenchy print from the spool, assist 0.6 / 0.2 s every 4 mm | 64 of 240 layers, 1972 mm extrusion, 474 pushes, 0 failed releases, no tangle pause. Stopped by hand at layer 64 for a nozzle clog. The file used 2 mm retraction at 40 mm/s. |
| 3DBenchy, 225 °C, retraction 1.5 mm at 25 mm/s, max volumetric speed 3.2 mm³/s | 33 of 240 layers, 179 pushes, 0 failed releases. Stopped by hand: the filament buckled out between the extruder gears and the hotend. The file ran 95-98% of the extrusion time at the 3.2 mm³/s cap. |
| 3DBenchy, 230 °C, retraction 1.5 mm at 25 mm/s, deretraction 15 mm/s, max volumetric speed 2.5 mm³/s | Complete: 240 layers, 80 min, 3926 mm of filament, 953 pushes, 0 failed releases, no tangle pause. Almost no stringing. The overhangs sagged. |

## Slicer settings for eSUN TPE 83A

The complete 3DBenchy print used these filament settings in Snapmaker Orca, 0.4 mm nozzle, process `0.20mm Standard @Snapmaker U1 (0.4 nozzle)`:

| Setting | Value |
|---|---|
| Nozzle temperature | 230 °C |
| Max volumetric speed | 2.5 mm³/s |
| Flow ratio | 1.045 |
| Retraction length | 1.5 mm |
| Retraction speed | 25 mm/s |
| Deretraction speed | 15 mm/s |
| Travel distance threshold | 3 mm |

Two failed prints narrowed these down. Retraction of 2 mm at 40 mm/s clogged the nozzle on the small cabin features. At 225 °C and 3.2 mm³/s the extruder pushed the filament out sideways below its gears.

## Limits

- Tested with eSUN TPE 83A only. Stiffer TPU springs back less after a push. Watch the first print with a new material.
- With the assist on, the drive wheel moves forward and back. The feeder odometer counts both directions, so it counts more than the extrusion. The stock tangle check on that toolhead compares these counts with the extrusion, so it is less likely to catch a real tangle. This is not tested.
- The release pulse moves the feeder gear towards the other channel of the same feeder for 40 ms. Its effect on filament loaded in that other channel during a print is not tested.
- `/oem/.debug` keeps all system changes over reboots, for example in `/etc`. To remove it, run `rm /oem/.debug` and reboot. The links in `klippy/extras` go with it.
- The module reads two private attributes of Snapmaker's `FeedMotor`, `_mutex_lock` and `_dir`. If a firmware renames them, the module prints `[flex_feed_assist] internal error, assist stopped` and the print continues without the assist.
- A Klipper restart in the middle of a push can leave the drive wheel engaged until the next feeder operation.

## Uninstall

```sh
curl -fsSL https://raw.githubusercontent.com/ggajoch/snapmaker-u1-flex-feed-assist/main/install.sh | sh -s uninstall
```

Then run `RESTART`. The settings stay in `config/extended/flex_feed_assist/`.

## Tests

```sh
git clone https://github.com/Snapmaker/u1-klipper
python3 tests/test_flex_feed_assist.py u1-klipper/klippy/extras
```

The test runs the module with a fake reactor, printer and MCU pins around Snapmaker's real `FeedMotor`, and checks the PWM edges it schedules. GitHub Actions runs it on every push.

## License

GPL-3.0-or-later. The module imports `filament_feed` from [Snapmaker/u1-klipper](https://github.com/Snapmaker/u1-klipper), which is GPL-3.0.
