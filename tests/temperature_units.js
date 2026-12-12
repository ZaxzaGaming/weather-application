async function testTemperatureUnits() {
    const originalPreferences = window.WeatherPreferences;
    let preferences = {temperatureUnit: "c", windSpeedUnit: "kts"};
    window.WeatherPreferences = {
        get: () => ({...preferences}),
        save: async patch => { preferences = {...preferences, ...patch}; }
    };
    let assertions = 0;

    function equal(actual, expected) {
        if(actual !== expected) {
            throw new Error(`Expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
        }
        assertions++;
    }

    function rejects(callback) {
        try {
            callback();
        } catch(error) {
            equal(error instanceof RangeError, true);
            return;
        }
        throw new Error("Expected an invalid unit to throw RangeError");
    }

    try {
        equal(TemperatureUnits.getUnit(), "c");
        equal(TemperatureUnits.format(0), "0.0 \u00b0C");
        equal(TemperatureUnits.convert(-40, "f"), -40);
        equal(TemperatureUnits.convert(0, "f"), 32);
        equal(TemperatureUnits.convert(100, "f"), 212);
        equal(TemperatureUnits.format(30, 1, "f"), "86.0 \u00b0F");
        equal(TemperatureUnits.format(35, 1, "f"), "95.0 \u00b0F");
        await TemperatureUnits.setUnit("f");
        equal(TemperatureUnits.getUnit(), "f");
        equal(TemperatureUnits.getLabel(), "\u00b0F");
        equal(TemperatureUnits.format(20), "68.0 \u00b0F");
        const saved = {...preferences};
        preferences = {temperatureUnit: "c", windSpeedUnit: "kts"};
        equal(TemperatureUnits.getUnit(), "c");
        preferences = saved;
        equal(TemperatureUnits.getUnit(), "f");
        rejects(() => TemperatureUnits.setUnit("kelvin"));
        rejects(() => TemperatureUnits.convert(20, "kelvin"));
        rejects(() => TemperatureUnits.getLabel("kelvin"));
        equal(WindSpeedUnits.convert(10, "kmh"), 18.52);
        return {assertions, passed: true};
    } finally {
        window.WeatherPreferences = originalPreferences;
    }
}
