"""JamFrame in Apple Home: a "Doorbell ring" switch.

Apple's Home app cannot start an automation from a doorbell press, but a rule made in the Eve app can
("when the doorbell is pressed, turn on Doorbell ring"). Turning the switch on rings JamFrame's doorbell
(the TV shows the camera); the switch turns itself off again a second later.

Pairing: the settings page shows the setup code and its QR code until the Home app has paired.
The pairing keys are kept in homekit.state next to this file: private, not in git.
"""

import logging
import os
import threading

try:
    from pyhap.accessory import Accessory
    from pyhap.accessory_driver import AccessoryDriver
    from pyhap.const import CATEGORY_SWITCH
except ImportError:      # HAP-python not installed: no Home switch, everything else works
    AccessoryDriver = None

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "homekit.state")
PORT = 51826

logging.getLogger("pyhap").setLevel(logging.WARNING)


def start(on_ring, name="JamFrame Doorbell", state=STATE, port=PORT):
    """Run the switch in the background; on_ring() is called each time it is turned on.
    Returns the driver (see pairing()), or None when HAP-python is missing or it could not start."""
    if AccessoryDriver is None:
        return None

    class Switch(Accessory):
        category = CATEGORY_SWITCH

        def __init__(self, driver):
            super().__init__(driver, name)
            self.on = self.add_preload_service("Switch").configure_char("On", setter_callback=self.set)

        def set(self, value):
            if not value:
                return
            print("doorbell: rung from Apple Home", flush=True)
            threading.Thread(target=on_ring, daemon=True).start()
            # back off, so the next press turns it on again
            self.driver.loop.call_later(1, lambda: self.on.set_value(False))

    try:
        driver = AccessoryDriver(port=port, persist_file=state)
        driver.add_accessory(Switch(driver))
    except Exception as e:
        print(f"Apple Home switch: could not start ({e})", flush=True)
        return None
    threading.Thread(target=driver.start, daemon=True).start()
    return driver


def pairing(driver):
    """For the settings page: whether the Home app has paired, and if not, the code to pair with."""
    if driver is None:
        return {"available": False}
    if driver.state.paired:
        return {"available": True, "paired": True}
    return {"available": True, "paired": False, "code": driver.state.pincode.decode(), "uri": setup_uri(driver)}


def setup_uri(driver):
    """The X-HM:// address the Home app's QR scanner reads (as pyhap's xhm_uri, without its base36 package)."""
    n = (driver.accessory.category & 0xFF) << 31 | 2 << 27 | int(driver.state.pincode.replace(b"-", b""))
    digits = ""
    while n:
        n, d = divmod(n, 36)
        digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[d] + digits
    return "X-HM://" + digits.rjust(9, "0") + driver.state.setup_id
