"""Moves the sound to the Bluetooth speaker and back again.

python speaker.py            show the outputs, the speaker and what's remembered
python speaker.py on         connect the speaker and use it
python speaker.py off        go back to the output used before it
python speaker.py disconnect drop the speaker's Bluetooth sound connection

"speaker" and "headphones" in apps.json change the names looked for.
"""
import ctypes
import json
import os
import sys
import threading
import time
import warnings

from volume import start_com

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "apps.json")
STATE = os.path.join(HERE, "audio_state.json")  # the output used before the speaker
SPEAKER = "MT"  # the name Windows shows in brackets, as in "Headphones (MT)"
FALLBACK = "Headphones (High Definition Audio Device)"  # if nothing is remembered
CONNECT_WAIT = 15  # seconds
ROLES = (0, 1, 2)  # console, multimedia, communications (calls)
ACTIVE, ALL_STATES = 1, 15
RECONNECT, DISCONNECT = 0, 1  # Windows' one-shot Bluetooth audio requests
SPEAKER_DELAY = 1.0  # seconds the speaker's sound arrives late
lock = threading.RLock()
on_speaker = False  # is music going to the speaker? kept up to date by Tracker


def lyric_delay():
    """How long to hold the lyrics back so they match what you hear."""
    if not on_speaker:
        return 0.0
    try:
        return float(setting("speaker_delay", SPEAKER_DELAY))
    except (TypeError, ValueError):
        return SPEAKER_DELAY


def setting(key, default):
    try:
        with open(SETTINGS, encoding="utf-8") as file:
            return json.load(file).get(key) or default
    except (OSError, ValueError, AttributeError):
        return default


def enumerator():
    start_com()
    from pycaw.pycaw import AudioUtilities
    return AudioUtilities.GetDeviceEnumerator()


def outputs():
    """[(id, name, ready?)] for every sound output Windows remembers."""
    from pycaw.pycaw import AudioUtilities
    listed = enumerator().EnumAudioEndpoints(0, ALL_STATES)
    found = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # old devices have unreadable properties
        for number in range(listed.GetCount()):
            device = listed.Item(number)
            name = AudioUtilities.CreateDevice(device).FriendlyName or ""
            found.append((device.GetId(), name, device.GetState() == ACTIVE))
    return found


def is_speaker(name, speaker=None):
    """"Headphones (MT)" or "Headset (MT Hands-Free)" for the speaker "MT"."""
    speaker = (speaker or setting("speaker", SPEAKER)).lower()
    name = name.lower()
    return f"({speaker})" in name or f"({speaker} hands-free" in name


def pick_speaker(devices, speaker=None):
    """The speaker's music output, ready ones first; never the call-quality one."""
    found = [d for d in devices
             if is_speaker(d[1], speaker) and "hands-free" not in d[1].lower()]
    return max(found, key=lambda d: d[2], default=None)


def defaults():
    """{role: id of the default output}"""
    devices = enumerator()
    found = {}
    for role in ROLES:
        try:
            found[role] = devices.GetDefaultAudioEndpoint(0, role).GetId()
        except OSError:
            pass  # no output at all
    return found


def set_default(device_id, roles):
    from pycaw.constants import ERole
    from pycaw.pycaw import AudioUtilities
    start_com()
    AudioUtilities.SetDefaultDevice(device_id, [ERole(role) for role in roles])


def load_state():
    try:
        with open(STATE, encoding="utf-8") as file:
            return {int(k): v for k, v in json.load(file).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def save_state(state):
    try:
        with open(STATE, "w", encoding="utf-8") as file:
            json.dump(state, file)
    except OSError as error:
        print("Speaker: couldn't save the old output:", error)


def updated_state(state, current, speaker_ids):
    """Remember every default that isn't the speaker; keep the rest as they were."""
    new = dict(state)
    new.update({role: i for role, i in current.items() if i not in speaker_ids})
    return new


class Tracker:
    """Notes the output in use, even when Windows switches to the speaker itself."""
    seen = None

    def update(self):
        global on_speaker
        with lock:
            current = defaults()
            if current == self.seen:
                return  # nothing changed, so nothing to look up
            speaker_ids = {d[0] for d in outputs() if is_speaker(d[1])}
            on_speaker = current.get(0) in speaker_ids
            state = load_state()
            new = updated_state(state, current, speaker_ids)
            if new != state:
                save_state(new)
            self.seen = current


def watch(interval=3):
    """Keeps the tracker up to date. Run it on its own thread, never the main one."""
    tracker, last_error = Tracker(), None
    while True:
        try:
            tracker.update()
            last_error = None
        except Exception as error:  # Windows audio errors come in many kinds
            if repr(error) != last_error:  # once, not every few seconds
                last_error = repr(error)
                print("Sound output check failed:", last_error)
        time.sleep(interval)


def bluetooth_request(device_id, request):
    """Ask the Bluetooth audio driver to connect or disconnect this output."""
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown, CLSCTX_ALL
    from ctypes import POINTER, c_uint, c_ulong, c_void_p, c_wchar_p

    class IConnector(IUnknown):
        _iid_ = GUID("{9C2C4058-23F5-41DE-877A-DF3AF236A09E}")
        _methods_ = [  # in Windows' order; only the last one is used
            COMMETHOD([], HRESULT, "GetType", (["out"], POINTER(c_uint), "kind")),
            COMMETHOD([], HRESULT, "GetDataFlow", (["out"], POINTER(c_uint), "flow")),
            COMMETHOD([], HRESULT, "ConnectTo", (["in"], c_void_p, "other")),
            COMMETHOD([], HRESULT, "Disconnect"),
            COMMETHOD([], HRESULT, "IsConnected", (["out"], POINTER(c_uint), "yes")),
            COMMETHOD([], HRESULT, "GetConnectedTo",
                      (["out"], POINTER(c_void_p), "other")),
            COMMETHOD([], HRESULT, "GetConnectorIdConnectedTo",
                      (["out"], POINTER(c_wchar_p), "name")),
            COMMETHOD([], HRESULT, "GetDeviceIdConnectedTo",
                      (["out"], POINTER(c_wchar_p), "name")),
        ]

    class IDeviceTopology(IUnknown):
        _iid_ = GUID("{2A07407E-6497-4A18-9787-32F79BD0D98F}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetConnectorCount",
                      (["out"], POINTER(c_uint), "count")),
            COMMETHOD([], HRESULT, "GetConnector", (["in"], c_uint, "number"),
                      (["out"], POINTER(POINTER(IConnector)), "connector")),
        ]

    class Property(ctypes.Structure):
        _fields_ = [("set", GUID), ("id", c_ulong), ("flags", c_ulong)]

    class IKsControl(IUnknown):
        _iid_ = GUID("{28F54685-06FD-11D2-B27A-00A0C9223196}")
        _methods_ = [
            COMMETHOD([], HRESULT, "KsProperty",
                      (["in"], POINTER(Property), "property"),
                      (["in"], c_ulong, "length"), (["in"], c_void_p, "data"),
                      (["in"], c_ulong, "size"),
                      (["in"], POINTER(c_ulong), "returned")),
        ]

    devices = enumerator()
    topology = devices.GetDevice(device_id).Activate(
        IDeviceTopology._iid_, CLSCTX_ALL, None).QueryInterface(IDeviceTopology)
    driver = topology.GetConnector(0).GetDeviceIdConnectedTo()
    control = devices.GetDevice(driver).Activate(
        IKsControl._iid_, CLSCTX_ALL, None).QueryInterface(IKsControl)
    wanted = Property(GUID("{7FA06C40-B8F6-4C7E-8556-E8C33A12E54D}"), request, 1)
    returned = c_ulong(0)
    control.KsProperty(ctypes.byref(wanted), ctypes.sizeof(wanted), None, 0,
                       ctypes.byref(returned))


def ask_speaker(request):
    """Send the request through each of the speaker's outputs. True if any took it."""
    import comtypes
    sent = False
    for device_id, name, _ in outputs():
        if not is_speaker(name):
            continue
        try:
            bluetooth_request(device_id, request)
            sent = True
        except (OSError, comtypes.COMError) as error:
            print(f"Speaker: {name} didn't take the request: {error}")
    return sent


def use_speaker():
    """-> (worked?, message for the screen)"""
    label = setting("speaker", SPEAKER)
    with lock:
        Tracker().update()  # note what's in use before anything changes
        speaker = pick_speaker(outputs())
        if speaker is None:
            return False, f"{label} isn't paired"
        if not speaker[2]:
            print("Speaker: connecting")
            ask_speaker(RECONNECT)
            deadline = time.time() + CONNECT_WAIT
            while speaker and not speaker[2] and time.time() < deadline:
                time.sleep(0.5)
                speaker = pick_speaker(outputs())
            if not speaker or not speaker[2]:
                return False, f"can't reach {label}. Is it on?"
            time.sleep(1.5)  # the first second of sound gets lost otherwise
        try:
            # calls stay where they are
            set_default(speaker[0], (0, 1))
        except OSError as error:
            print("Speaker: couldn't switch:", error)
            return False, "couldn't switch to speaker"
    return True, f"Sound on {label}"


def restore_plan(state, current, devices, speaker_ids, fallback):
    """{role: (id, name)} to switch to. Only music, plus calls if on the speaker."""
    ready = {i: name for i, name, active in devices
             if active and i not in speaker_ids}
    spare = next((i for i, name in ready.items() if name == fallback), None)
    plan = {}
    for role in ROLES:
        if role == 2 and current.get(role) not in speaker_ids:
            continue
        target = state.get(role)
        if target not in ready:
            target = spare
        if target:
            plan[role] = (target, ready[target])
    return plan


def use_previous():
    """Back to the output that was in use before the speaker."""
    with lock:
        Tracker().update()
        devices = outputs()
        speaker_ids = {d[0] for d in devices if is_speaker(d[1])}
        current = defaults()
        if current.get(0) not in speaker_ids and current.get(1) not in speaker_ids:
            return True, "Not on the speaker"
        plan = restore_plan(load_state(), current, devices, speaker_ids,
                            setting("headphones", FALLBACK))
        if 0 not in plan:
            return False, "no headphones found"
        try:
            for role, (device_id, _) in plan.items():
                set_default(device_id, (role,))
        except OSError as error:
            print("Speaker: couldn't switch back:", error)
            return False, "couldn't switch back"
        name = plan[0][1]
        print("Speaker: back to", name)
    return True, "Back to " + name.split(" (")[0].lower()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action == "on":
        print(use_speaker())
    elif action == "off":
        print(use_previous())
    elif action == "disconnect":
        print("sent" if ask_speaker(DISCONNECT) else "not sent")
    names = {}
    for device_id, name, active in outputs():
        names[device_id] = name
        if active or is_speaker(name):
            print(f"{'ready' if active else 'off  '}  {name}")
    for label, found in (("default", defaults()), ("remembered", load_state())):
        print(label, {role: names.get(i, i) for role, i in found.items()})
