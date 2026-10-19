-- Version 001: history tables required by database.py.
-- Review and apply manually through the deployment's migration process.

CREATE TABLE IF NOT EXISTS sensor_history (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `timestamp` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    temperature DECIMAL(8, 3) NULL,
    humidity DECIMAL(8, 3) NULL,
    moisture DECIMAL(8, 3) NULL,
    PRIMARY KEY (id),
    INDEX ix_sensor_history_timestamp (`timestamp`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS device_history (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `timestamp` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    online TINYINT(1) NOT NULL DEFAULT 0,
    fan TINYINT(1) NOT NULL DEFAULT 0,
    ventilation_fan TINYINT(1) NOT NULL DEFAULT 0,
    peltier TINYINT(1) NOT NULL DEFAULT 0,
    pump TINYINT(1) NOT NULL DEFAULT 0,
    humidifier TINYINT(1) NOT NULL DEFAULT 0,
    grow_light TINYINT(1) NOT NULL DEFAULT 0,
    PRIMARY KEY (id),
    INDEX ix_device_history_timestamp (`timestamp`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS command_history (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `timestamp` TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    device VARCHAR(64) NOT NULL,
    action VARCHAR(16) NOT NULL,
    duration INT UNSIGNED NULL DEFAULT NULL,
    source VARCHAR(32) NOT NULL,
    PRIMARY KEY (id),
    INDEX ix_command_history_timestamp (`timestamp`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
