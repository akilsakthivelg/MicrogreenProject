import mysql.connector

from config import load_backend_env, load_settings


def get_connection():
    load_backend_env()
    settings = load_settings()
    if not settings["enable_database"]:
        raise RuntimeError("Database access is disabled. Set ENABLE_DATABASE=true to enable it.")
    return mysql.connector.connect(**settings["mysql"])


def test_connection():
    connection = None

    try:
        connection = get_connection()

        if connection.is_connected():
            print("================================")
            print("Connected to MySQL!")
            print("================================")

    except mysql.connector.Error as error:
        print("MySQL connection failed.")
        print("Error type:", type(error).__name__)

    finally:
        if connection and connection.is_connected():
            connection.close()
            print("MySQL connection closed.")


if __name__ == "__main__":
    test_connection()


def save_sensor_data(temperature, humidity, moisture):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        query = """
            INSERT INTO sensor_history
            (temperature, humidity, moisture)
            VALUES (%s, %s, %s)
        """

        values = (temperature, humidity, moisture)

        cursor.execute(query, values)
        connection.commit()

        print("Sensor data saved to MySQL.")

    except mysql.connector.Error as error:
        print("Failed to save sensor data.")
        print("Error type:", type(error).__name__)

    finally:
        if cursor:
            cursor.close()

        if connection and connection.is_connected():
            connection.close()


def save_device_status(
    online,
    fan,
    ventilation_fan,
    peltier,
    pump,
    humidifier,
    grow_light
):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        query = """
            INSERT INTO device_history
            (
                online,
                fan,
                ventilation_fan,
                peltier,
                pump,
                humidifier,
                grow_light
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """

        values = (
            online,
            fan,
            ventilation_fan,
            peltier,
            pump,
            humidifier,
            grow_light
        )

        cursor.execute(query, values)
        connection.commit()

        print("Device status saved to MySQL.")

    except mysql.connector.Error as error:
        print("Failed to save device status.")
        print("Error type:", type(error).__name__)

    finally:
        if cursor:
            cursor.close()

        if connection and connection.is_connected():
            connection.close()


def save_command(device, action, duration, source):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        query = """
            INSERT INTO command_history
            (device, action, duration, source)
            VALUES (%s, %s, %s, %s)
        """

        values = (
            device,
            action,
            duration,
            source
        )

        cursor.execute(query, values)
        connection.commit()

        print("Command saved to MySQL.")

    except mysql.connector.Error as error:
        print("Failed to save command.")
        print("Error type:", type(error).__name__)

    finally:
        if cursor:
            cursor.close()

        if connection and connection.is_connected():
            connection.close()


def get_sensor_history(limit=100):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        query = """
            SELECT
                id,
                timestamp,
                temperature,
                humidity,
                moisture
            FROM sensor_history
            ORDER BY id DESC
            LIMIT %s
        """

        cursor.execute(query, (limit,))
        return cursor.fetchall()

    except mysql.connector.Error as error:
        print("Failed to get sensor history.")
        print("Error type:", type(error).__name__)
        return []

    finally:
        if cursor:
            cursor.close()

        if connection and connection.is_connected():
            connection.close()


def get_device_history(limit=100):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        query = """
            SELECT *
            FROM device_history
            ORDER BY id DESC
            LIMIT %s
        """

        cursor.execute(query, (limit,))
        return cursor.fetchall()

    except mysql.connector.Error as error:
        print("Failed to get device history.")
        print("Error type:", type(error).__name__)
        return []

    finally:
        if cursor:
            cursor.close()

        if connection and connection.is_connected():
            connection.close()


def get_command_history(limit=100):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        query = """
            SELECT *
            FROM command_history
            ORDER BY id DESC
            LIMIT %s
        """

        cursor.execute(query, (limit,))
        return cursor.fetchall()

    except mysql.connector.Error as error:
        print("Failed to get command history.")
        print("Error:", error)
        return []

    finally:
        if cursor:
            cursor.close()

        if connection and connection.is_connected():
            connection.close()
