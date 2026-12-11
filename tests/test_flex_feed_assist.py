"""Self-check for flex_feed_assist.py: fake reactor, printer and MCU pins around the real
FeedMotor from Snapmaker's filament_feed.py, so the PWM edges below are the ones the real
motor code would schedule.  Run:  python3 tests/test_flex_feed_assist.py <u1-klipper>/klippy/extras"""
import os, sys, types

HERE = os.path.dirname(os.path.abspath(__file__))
EXTRAS = sys.argv[1]
pkg = types.ModuleType('extras')
pkg.__path__ = [os.path.join(HERE, '..', 'klipper'), EXTRAS]
sys.modules['extras'] = pkg
from extras import flex_feed_assist, filament_feed as ff

# The fake feeder mimics FilamentFeed attributes by name: make sure they exist in the source.
src = open(ff.__file__, encoding='utf-8').read()
for attr in ['channel_active', 'channel_state', 'filament_ch', 'motor_tachometer', 'motor',
             "config['auto_mode']", 'motor_speed_hang_neutral_a',
             'motor_speed_hang_neutral_b', 'motor_hang_neutral_time']:
    assert 'self.%s' % attr in src, attr

class Reactor:
    NOW, NEVER = 0., 9999999999999999.
    def __init__(self):
        self.now = 1000.
        self.on_pause = None
    def monotonic(self):
        return self.now
    def pause(self, waketime):
        self.now = max(self.now, waketime)
        if self.on_pause:
            self.on_pause()
        return self.now
    def register_timer(self, cb, waketime=NEVER):
        return [cb, waketime]
    def unregister_timer(self, t):
        t[1] = self.NEVER

class Mcu:
    def estimated_print_time(self, systime):
        return systime

class Pin:
    def __init__(self, name, log, tach):
        self.name, self.log, self.tach = name, log, tach
    def setup_max_duration(self, d): pass
    def setup_cycle_time(self, c, hw=False): pass
    def setup_start_value(self, s, sd): pass
    def get_mcu(self):
        return Mcu()
    def set_pwm(self, print_time, value):
        self.log.append((self.name, round(print_time, 4), value))
        if value > 0:
            self.tach.counts += self.tach.spin

class Tach:
    counts, spin = 0, 25   # test 1: +25..28 motor counts per neutral pulse
    def get_counts(self):
        return self.counts

class Printer:
    def __init__(self, reactor):
        self.reactor, self.objects, self.handlers = reactor, {}, {}
    def get_reactor(self):
        return self.reactor
    def lookup_object(self, name, default=KeyError):
        if name in self.objects:
            return self.objects[name]
        if default is KeyError:
            raise KeyError(name)
        return default
    def lookup_objects(self, module):
        return [(n, o) for n, o in self.objects.items() if n.startswith(module + ' ')]
    def register_event_handler(self, event, cb):
        self.handlers.setdefault(event, []).append(cb)
    def send_event(self, event, *args):
        for cb in self.handlers.get(event, []):
            cb(*args)

class Config:
    def __init__(self, printer):
        self.printer = printer
    def get_printer(self):
        return self.printer
    def getfloat(self, name, default, **kw):
        return default
    def getboolean(self, name, default):
        return default

class GCode:
    def __init__(self):
        self.commands, self.messages = {}, []
    def register_command(self, name, func, desc=None):
        self.commands[name] = func
    def respond_info(self, msg):
        self.messages.append(msg)

class GCmd:
    def __init__(self, gcode, **params):
        self.gcode, self.params = gcode, params
    def get_int(self, name, default, **kw):
        return int(self.params.get(name, default)) if name in self.params else default
    def get_float(self, name, default, **kw):
        return float(self.params[name]) if name in self.params else default
    def respond_info(self, msg):
        self.gcode.messages.append(msg)

class Extruder:
    pos = 0.
    def find_past_position(self, print_time):
        return self.pos

reactor = Reactor()
printer = Printer(reactor)
gcode = GCode()
log = []
printer.objects.update({
    'gcode': gcode, 'mcu': Mcu(),
    'print_task_config': types.SimpleNamespace(print_task_config={
        'filament_type': ['TPE -83A', 'NONE', 'PETG', 'NONE']}),
    'machine_state_manager': types.SimpleNamespace(status={'action_code': 'IDLE'}),
})
printer.objects['machine_state_manager'].get_status = \
    lambda: printer.objects['machine_state_manager'].status

def make_feed(name, chs):
    tach = Tach()
    pins = types.SimpleNamespace(setup_pin=lambda kind, pin: Pin(pin, log, tach))
    cfg = ff.FeedMotorPwmCfg()
    cfg.a_pin, cfg.b_pin = name + ':A', name + ':B'
    motor = ff.FeedMotor(types.SimpleNamespace(lookup_object=lambda n: pins), reactor, cfg)
    return types.SimpleNamespace(
        filament_ch=chs, channel_active=None, motor=motor, motor_tachometer=tach,
        channel_state=[ff.FEED_STA_LOAD_FINISH] * 2, config={'auto_mode': [True, True]},
        motor_speed_hang_neutral_a=ff.FEED_MOTOR_SPEED_HANG_NEUTRAL_A,
        motor_speed_hang_neutral_b=ff.FEED_MOTOR_SPEED_HANG_NEUTRAL_B,
        motor_hang_neutral_time=ff.FEED_MOTOR_HANG_NEUTRAL_TIME)

# [filament_feed left] filament_ch_1=1, filament_ch_2=0; right 2, 3 (live printer config)
left, right = make_feed('left', [1, 0]), make_feed('right', [2, 3])
printer.objects.update({'filament_feed left': left, 'filament_feed right': right})
ext = [Extruder() for i in range(4)]
printer.objects.update({'extruder': ext[0], 'extruder1': ext[1],
                        'extruder2': ext[2], 'extruder3': ext[3]})

assist = flex_feed_assist.load_config(Config(printer))
printer.send_event('klippy:ready')
types_ = printer.objects['print_task_config'].print_task_config['filament_type']
mapping = {idx: (feed, ch) for idx, e, feed, ch in assist.channels}
assert mapping == {0: (left, 1), 1: (left, 0), 2: (right, 0), 3: (right, 1)}, mapping

def tick():
    del log[:]
    t0 = reactor.now
    assist._tick(reactor.now)
    return reactor.now - t0

def pulses():
    """[(pin, value, duration)] for every non-zero PWM edge in the log"""
    out = []
    for i, (pin, t, v) in enumerate(log):
        if v > 0:
            t_off = next(t2 for p2, t2, v2 in log[i + 1:] if p2 == pin and v2 == 0)
            out.append((pin, v, round(t_off - t, 4)))
    return out

def start_print():
    printer.send_event('print_stats:new_task_start')
    printer.send_event('print_stats:start')
    assert tick() == 0 and not log          # first tick only takes the baseline

# Not printing: no push however far the TPE extruder moves.
ext[0].pos += 10
assert tick() == 0 and not log

# Print start (fires before PRINT_START): push after every 4 mm on T1 = left channel 1.
start_print()
ext[0].pos += 3.9
assert tick() == 0 and not log
ext[0].pos += 0.2
dt = tick()
assert pulses() == [('left:B', 0.6, 0.2), ('left:A', 1.0, 0.04)], pulses()  # push, then neutral
assert 0.6 < dt < 0.75, dt               # whole cycle, spent in the assist's own timer
assert assist.pushes == 1 and assist.engaged is None

# Retract and unretract do not count; the next 4 mm do.
ext[0].pos -= 2; assert tick() == 0 and not log
ext[0].pos += 2; assert tick() == 0 and not log
ext[0].pos += 4; tick(); assert assist.pushes == 2

# Busy or ineligible feeder: no push, and that extrusion is not owed a push later.
def busy(set_, clear):
    set_()
    ext[0].pos += 10
    assert tick() == 0 and not log
    clear()
    assert tick() == 0 and not log
busy(lambda: setattr(left, 'channel_active', 0), lambda: setattr(left, 'channel_active', None))
busy(lambda: setattr(left.motor, '_mutex_lock', True), lambda: setattr(left.motor, '_mutex_lock', False))
busy(lambda: setattr(left.motor, '_dir', ff.FEED_MOTOR_DIR_A),
     lambda: setattr(left.motor, '_dir', ff.FEED_MOTOR_DIR_IDLE))
busy(lambda: left.channel_state.__setitem__(1, ff.FEED_STA_LOAD_FEEDING),
     lambda: left.channel_state.__setitem__(1, ff.FEED_STA_LOAD_FINISH))
busy(lambda: left.config['auto_mode'].__setitem__(1, False),
     lambda: left.config['auto_mode'].__setitem__(1, True))
msm = printer.objects['machine_state_manager']
busy(lambda: msm.status.update(action_code='EXTRUDER_FLOW_CALIBRATING'),
     lambda: msm.status.update(action_code='IDLE'))
ext[0].pos += 4; tick(); assert assist.pushes == 3

# PETG toolhead never pushes; TPE on T2 (left channel 0) and TPU on T4 (right channel 1) do.
ext[2].pos += 10; assert tick() == 0 and not log
types_[1] = 'tpe 85A'; types_[3] = 'TPU'
tick(); tick()                           # baselines for the newly TPE toolheads
ext[1].pos += 4; tick()
assert pulses() == [('left:A', 0.6, 0.2), ('left:B', 0.9, 0.04)], pulses()
ext[3].pos += 4; tick()
assert pulses() == [('right:B', 0.6, 0.2), ('right:A', 1.0, 0.04)], pulses()
types_[1] = types_[3] = 'NONE'

# Pause stops pushing; resume (print_stats:start again) takes a fresh baseline.
printer.send_event('print_stats:paused')
ext[0].pos += 20; assert tick() == 0 and not log
printer.send_event('print_stats:start')
assert tick() == 0 and not log
ext[0].pos += 4; tick(); assert pulses()[0] == ('left:B', 0.6, 0.2)

# A stock operation grabs the motor between push and neutral: the assist leaves the motor
# alone, then releases the wheel once the motor is free, even after the print has stopped.
calls = []
def stock_starts():
    calls.append(1)
    if len(calls) == 2:                 # 1 = FeedMotor's own wait, 2 = settle before neutral
        left.channel_active = 1
reactor.on_pause = stock_starts
ext[0].pos += 4; tick()
reactor.on_pause = None
assert pulses() == [('left:B', 0.6, 0.2)] and assist.engaged == (left, 1)
printer.send_event('print_stats:stop')
assert tick() == 0 and not log          # motor still busy
left.channel_active = None
tick()
assert pulses() == [('left:A', 1.0, 0.04)] and assist.engaged is None

# Neutral without a tach rise: one retry like _hang_neutral, then counted as failed.
start_print()
left.motor_tachometer.spin = 0
ext[0].pos += 4; tick()
assert pulses() == [('left:B', 0.6, 0.2), ('left:A', 1.0, 0.04), ('left:A', 1.0, 0.04)], pulses()
assert assist.neutral_fails == 1 and assist.engaged is None
left.motor_tachometer.spin = 25

# FLEX_FEED_ASSIST ENABLE=0 holds for this print only; the next print starts enabled.
gcode.commands['FLEX_FEED_ASSIST'](GCmd(gcode, ENABLE=0))
ext[0].pos += 10; assert tick() == 0 and not log
start_print()
assert assist.enabled and assist.pushes == 0
ext[0].pos += 4; tick(); assert assist.pushes == 1
gcode.commands['FLEX_FEED_ASSIST'](GCmd(gcode, EVERY=6, VALUE=0.5))
assert 'every=6.0 value=0.50' in gcode.messages[-1], gcode.messages[-1]
assert assist.get_status()['pushes'] == 1

# Shutdown: the timer is gone.
printer.send_event('klippy:shutdown')
assert assist.timer is None
print("flex_feed_assist self-check: all assertions passed")
