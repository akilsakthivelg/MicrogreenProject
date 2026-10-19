# Stores the latest state of the microgreen system

latest_sensors = {
    "temperature": None,
    "humidity": None,
    "moisture": None
}

latest_status = {
    "online": False,
    "fan": False,
    "ventilation_fan": False,
    "peltier": False,
    "pump": False,
    "humidifier": False,
    "grow_light": False
}


def update_sensors(data):
    """Update the latest sensor values."""
    latest_sensors.update(data)


def update_status(data):
    """Update the latest device status."""
    latest_status.update(data)


def get_sensors():
    """Return the latest sensor values."""
    return latest_sensors.copy()


def get_status():
    """Return the latest device status."""
    return latest_status.copy()