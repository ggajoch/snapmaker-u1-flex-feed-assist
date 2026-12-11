# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright (c) 2026 @ggajoch
# https://github.com/ggajoch/snapmaker-u1-flex-feed-assist
#
# Flexible filament feed assist for the Snapmaker U1 side feeders (klippy extra, section
# [flex_feed_assist]). While a print runs, every `every` mm of extrusion on a toolhead whose
# loaded filament is TPE or TPU (print_task_config filament_type contains "TPE" or "TPU"),
# push that filament with its feeder motor for `time` s at `value`, then give the neutral
# pulse that releases the drive wheel.
# All motor work runs in this module's own reactor timer: FeedMotor's waits park only this
# timer's greenlet, never the G-code queue, so virtual_sdcard keeps feeding moves.
# The feeder is used only while stock code leaves it idle. Modelled on filament_entangle_detect.py.
import logging
from . import filament_feed as ff

CHECK_INTERVAL = 0.25
REBASE_DROP = 50.       # an E drop this large is an unload or a position reset, not a retract
NEUTRAL_SETTLE = 0.105  # FilamentFeed._hang_neutral waits this long before and after a pulse
NEUTRAL_MIN_COUNTS = 5  # FilamentFeed._hang_neutral: released once the motor tach rises more
MATERIALS = ('TPE', 'TPU')  # matched in filament_type, case ignored

class FlexFeedAssist:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.every = config.getfloat('every', 4., above=0.)
        self.value = config.getfloat('value', 0.6, above=0., maxval=1.)
        self.time = config.getfloat('time', 0.2, above=0., maxval=1.)
        self.default_enabled = config.getboolean('enable', True)
        self.enabled = self.default_enabled
        self.printing = False
        self.channels = []    # (extruder_index, extruder, filament_feed, feeder channel)
        self.last_pos = {}
        self.engaged = None   # (filament_feed, channel) pushed, wheel not yet released
        self.pushes = self.neutral_fails = 0
        self.timer = None
        self.gcode.register_command('FLEX_FEED_ASSIST', self.cmd_FLEX_FEED_ASSIST,
                                    desc=self.cmd_FLEX_FEED_ASSIST_help)
        for event, handler in [('klippy:ready', self._handle_ready),
                               ('klippy:shutdown', self._handle_shutdown),
                               ('print_stats:new_task_start', self._handle_new_task),
                               ('print_stats:start', self._handle_start),
                               ('print_stats:paused', self._handle_stop),
                               ('print_stats:stop', self._handle_stop)]:
            self.printer.register_event_handler(event, handler)

    def _handle_ready(self):
        self.ptc = self.printer.lookup_object('print_task_config')
        self.msm = self.printer.lookup_object('machine_state_manager', None)
        self.estimated_print_time = self.printer.lookup_object('mcu').estimated_print_time
        for name, feed in self.printer.lookup_objects('filament_feed'):
            for ch, idx in enumerate(feed.filament_ch):
                ext = self.printer.lookup_object(
                    'extruder' if idx == 0 else 'extruder%d' % idx, None)
                if ext is not None:
                    self.channels.append((idx, ext, feed, ch))
        self.timer = self.reactor.register_timer(self._tick, self.reactor.monotonic() + 1.)

    def _handle_shutdown(self):
        # The MCU drops the motor PWM to 0 by itself; no neutral is possible after shutdown.
        if self.timer is not None:
            self.reactor.unregister_timer(self.timer)
            self.timer = None

    def _handle_new_task(self):   # a new print, not a resume
        self.enabled = self.default_enabled
        self.pushes = 0

    def _handle_start(self):      # print start and every resume, before the file's first line
        self.printing = True
        self.last_pos = {}

    def _handle_stop(self):       # pause, cancel, complete, error; a cycle in flight still ends in neutral
        self.printing = False

    def _motor_free(self, feed):
        m = feed.motor
        return (feed.channel_active is None and not m._mutex_lock
                and m._dir == ff.FEED_MOTOR_DIR_IDLE)

    def _can_push(self, feed, ch):
        action = str(self.msm.get_status()['action_code']) if self.msm is not None else ''
        return (self._motor_free(feed) and feed.config['auto_mode'][ch]
                and feed.channel_state[ch] == ff.FEED_STA_LOAD_FINISH
                and 'FLOW_CALIBRATING' not in action)

    def _tick(self, eventtime):
        try:
            if self.engaged is not None and self._motor_free(self.engaged[0]):
                self._neutral(*self.engaged)
            if self.printing and self.enabled:
                self._check_extrusion()
        except Exception:
            logging.exception("[flex_feed_assist] stopped")
            self.gcode.respond_info("[flex_feed_assist] internal error, assist stopped (see klippy.log)")
            return self.reactor.NEVER
        return self.reactor.monotonic() + CHECK_INTERVAL

    def _check_extrusion(self):
        types = self.ptc.print_task_config['filament_type']
        print_time = self.estimated_print_time(self.reactor.monotonic())
        for idx, ext, feed, ch in self.channels:
            if not any(m in str(types[idx]).upper() for m in MATERIALS):
                continue
            pos = ext.find_past_position(print_time)
            last = self.last_pos.get(idx)
            if last is None or pos < last - REBASE_DROP or not self._can_push(feed, ch):
                # (re)baseline: extrusion while stock code owns the feeder is not owed a push
                self.last_pos[idx] = pos
            elif pos - last >= self.every:
                self.last_pos[idx] = pos
                self._push(feed, ch)
                return  # a cycle takes ~0.7 s; positions are read again on the next tick

    def _push(self, feed, ch):
        # Feed direction as in FilamentFeed.cmd_FEED_MOTOR_ONE_CYCLE: channel 0 = DIR_A, 1 = DIR_B.
        push = ff.FEED_MOTOR_DIR_A if ch == ff.FEED_CHANNEL_1 else ff.FEED_MOTOR_DIR_B
        self.engaged = (feed, ch)
        feed.motor.run_one_cycle(push, self.value, self.time)
        self.pushes += 1
        self.reactor.pause(self.reactor.monotonic() + NEUTRAL_SETTLE)
        self._neutral(feed, ch)

    def _neutral(self, feed, ch):
        # FilamentFeed._hang_neutral, except that it yields to a stock operation that took the
        # motor meanwhile; _tick then retries once the motor is free.
        if ch == ff.FEED_CHANNEL_1:
            back, value = ff.FEED_MOTOR_DIR_B, feed.motor_speed_hang_neutral_b
        else:
            back, value = ff.FEED_MOTOR_DIR_A, feed.motor_speed_hang_neutral_a
        start = feed.motor_tachometer.get_counts()
        for attempt in range(2):
            if not self._motor_free(feed):
                return
            feed.motor.run_one_cycle(back, value, feed.motor_hang_neutral_time)
            self.reactor.pause(self.reactor.monotonic() + NEUTRAL_SETTLE)
            if feed.motor_tachometer.get_counts() - start > NEUTRAL_MIN_COUNTS:
                self.engaged = None
                return
        self.engaged = None
        self.neutral_fails += 1
        logging.warning("[flex_feed_assist] extruder%d: no motor tach rise after two neutral pulses",
                        feed.filament_ch[ch])

    cmd_FLEX_FEED_ASSIST_help = ("Flex feed assist status; FLEX_FEED_ASSIST ENABLE=0|1 (this print)"
                                 " EVERY=mm VALUE=0..1 TIME=s (until restart)")
    def cmd_FLEX_FEED_ASSIST(self, gcmd):
        enable = gcmd.get_int('ENABLE', None, minval=0, maxval=1)
        if enable is not None:
            self.enabled = bool(enable)
            self.last_pos = {}
        self.every = gcmd.get_float('EVERY', self.every, above=0.)
        self.value = gcmd.get_float('VALUE', self.value, above=0., maxval=1.)
        self.time = gcmd.get_float('TIME', self.time, above=0., maxval=1.)
        gcmd.respond_info("flex_feed_assist: enabled=%d printing=%d every=%.1f value=%.2f time=%.2f"
                          " pushes=%d neutral_fails=%d" % (
                              self.enabled, self.printing, self.every, self.value,
                              self.time, self.pushes, self.neutral_fails))

    def get_status(self, eventtime=None):
        return {'enabled': self.enabled, 'printing': self.printing, 'pushes': self.pushes,
                'neutral_fails': self.neutral_fails, 'every': self.every,
                'value': self.value, 'time': self.time}

def load_config(config):
    return FlexFeedAssist(config)
