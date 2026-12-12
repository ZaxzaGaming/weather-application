(function () {
    const UNITS = {
        kts: {label: "kts", factor: 1},
        mph: {label: "mph", factor: 1.150779},
        kmh: {label: "km/h", factor: 1.852},
        ms: {label: "m/s", factor: 0.514444}
    };

    function getUnit() {
        return window.WeatherPreferences.get().windSpeedUnit;
    }

    function setUnit(unit) {
        if (!Object.hasOwn(UNITS, unit)) {
            throw new RangeError(`Unsupported wind speed unit: ${unit}`);
        }
        return window.WeatherPreferences.save({windSpeedUnit: unit});
    }

    function convert(value, unit = getUnit()) {
        return value * UNITS[unit].factor;
    }

    function format(value, digits = 1, unit = getUnit()) {
        return `${convert(value, unit).toFixed(digits)} ${UNITS[unit].label}`;
    }

    function toKnots(value, unit = getUnit()) {
        return value / UNITS[unit].factor;
    }

    window.WindSpeedUnits = Object.freeze({
        getUnit,
        setUnit,
        convert,
        toKnots,
        format,
        getLabel: unit => UNITS[unit || getUnit()].label,
        getUnits: () => Object.keys(UNITS)
    });
})();

(function () {
    const UNITS = {
        c: {label: "\u00b0C"},
        f: {label: "\u00b0F"}
    };

    function getUnit() {
        return window.WeatherPreferences.get().temperatureUnit;
    }

    function validateUnit(unit) {
        if (!Object.hasOwn(UNITS, unit)) {
            throw new RangeError(`Unsupported temperature unit: ${unit}`);
        }
    }

    function setUnit(unit) {
        validateUnit(unit);
        return window.WeatherPreferences.save({temperatureUnit: unit});
    }

    function convert(value, unit = getUnit()) {
        validateUnit(unit);
        return unit === "f" ? value * 9 / 5 + 32 : value;
    }

    function format(value, digits = 1, unit = getUnit()) {
        return `${convert(value, unit).toFixed(digits)} ${UNITS[unit].label}`;
    }

    function toCelsius(value, unit = getUnit()) {
        validateUnit(unit);
        return unit === "f" ? (value - 32) * 5 / 9 : value;
    }

    window.TemperatureUnits = Object.freeze({
        getUnit,
        setUnit,
        convert,
        toCelsius,
        format,
        getLabel: (unit = getUnit()) => {
            validateUnit(unit);
            return UNITS[unit].label;
        }
    });
})();
