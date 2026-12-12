const THRESHOLD_DEFAULTS = WeatherPreferences.defaults().thresholds;

const PREFERENCES_STATUS = document.getElementById("preferencesStatus");
const windSpeedUnitSelect = document.getElementById("windSpeedUnit");
const windSpeedUnitStatus = document.getElementById("windSpeedUnitStatus");
const temperatureUnitSelect = document.getElementById("temperatureUnit");
const temperatureUnitStatus = document.getElementById("temperatureUnitStatus");

function loadThresholds() {
    return WeatherPreferences.get().thresholds;
}

const WIND_THRESHOLD_KEYS = ["windSpeedWarning", "windSpeedDanger"];
const TEMPERATURE_THRESHOLD_KEYS = ["temperatureWarning", "temperatureDanger"];

function roundDisplay(value) {
    return Math.round(value * 100) / 100;
}

function thresholdToDisplay(key, value) {
    if (WIND_THRESHOLD_KEYS.includes(key)) return roundDisplay(WindSpeedUnits.convert(value));
    if (TEMPERATURE_THRESHOLD_KEYS.includes(key)) return roundDisplay(TemperatureUnits.convert(value));
    return value;
}

function thresholdFromDisplay(key, value) {
    if (WIND_THRESHOLD_KEYS.includes(key)) return WindSpeedUnits.toKnots(value);
    if (TEMPERATURE_THRESHOLD_KEYS.includes(key)) return TemperatureUnits.toCelsius(value);
    return value;
}

function updateThresholdUnitLabels() {
    document.querySelectorAll("[data-wind-unit-label]").forEach(el => {
        el.textContent = WindSpeedUnits.getLabel();
    });
    document.querySelectorAll("[data-temperature-unit-label]").forEach(el => {
        el.textContent = TemperatureUnits.getLabel();
    });
    TEMPERATURE_THRESHOLD_KEYS.forEach(key => {
        const input = document.getElementById(key);
        if (!input) return;
        input.min = roundDisplay(TemperatureUnits.convert(-50));
        input.max = roundDisplay(TemperatureUnits.convert(100));
    });
}

function updateThresholdForm() {
    const thresholds = loadThresholds();
    updateThresholdUnitLabels();
    Object.entries(THRESHOLD_DEFAULTS).forEach(([key]) => {
        const input = document.getElementById(key);
        if (input) input.value = thresholdToDisplay(key, thresholds[key]);
    });
}

document.getElementById("threshold-form").addEventListener("submit", async event => {
    event.preventDefault();
    WeatherNotification.clear();
    const values = {};
    for (const key of Object.keys(THRESHOLD_DEFAULTS)) {
        const input = document.getElementById(key);
        const value = Number(input.value);
        if (!Number.isFinite(value) || !input.checkValidity()) {
            input.reportValidity();
            return;
        }
        values[key] = thresholdFromDisplay(key, value);
    }
    if (values.windSpeedWarning > values.windSpeedDanger ||
        values.electricFieldWarning > values.electricFieldDanger ||
        values.humidityWarning > values.humidityDanger ||
        values.temperatureWarning > values.temperatureDanger ||
        values.pressureDanger > values.pressureWarning) {
        PREFERENCES_STATUS.textContent = "Warning and dangerous thresholds are in the wrong order.";
        return;
    }
    try {
        await WeatherPreferences.save({thresholds: values});
        WeatherNotification.show("Thresholds saved to your account.", PREFERENCES_STATUS);
        PREFERENCES_STATUS.classList.remove("status-reset");
    } catch (error) {
        PREFERENCES_STATUS.textContent = error.message;
    }
});

document.getElementById("reset-defaults").addEventListener("click", async () => {
    WeatherNotification.clear();
    try {
        await WeatherPreferences.save({thresholds: THRESHOLD_DEFAULTS});
        updateThresholdForm();
        WeatherNotification.show("Default thresholds restored for this account.", PREFERENCES_STATUS);
        PREFERENCES_STATUS.classList.add("status-reset");
    } catch (error) {
        PREFERENCES_STATUS.textContent = error.message;
    }
});

windSpeedUnitSelect.value = window.WindSpeedUnits.getUnit();
windSpeedUnitSelect.addEventListener("change", async () => {
    WeatherNotification.clear();
    try {
        await window.WindSpeedUnits.setUnit(windSpeedUnitSelect.value);
        WeatherNotification.show("Wind speed unit saved to your account.", windSpeedUnitStatus);
    } catch (error) {
        console.error("Could not save wind speed unit preference", error);
        windSpeedUnitStatus.textContent = "Could not save the wind speed unit preference.";
    }
});
temperatureUnitSelect.value = TemperatureUnits.getUnit();
temperatureUnitSelect.addEventListener("change", async () => {
    WeatherNotification.clear();
    try {
        await TemperatureUnits.setUnit(temperatureUnitSelect.value);
        WeatherNotification.show("Temperature unit saved to your account.", temperatureUnitStatus);
    } catch (error) {
        console.error("Could not save temperature unit preference", error);
        temperatureUnitStatus.textContent = "Could not save the temperature unit preference.";
    }
});

document.getElementById("change-password-form").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = document.getElementById("changePasswordButton");
    const status = document.getElementById("passwordStatus");
    const newPassword = document.getElementById("newPassword").value;
    if (newPassword !== document.getElementById("confirmPassword").value) {
        status.textContent = "The new passwords do not match.";
        return;
    }

    button.disabled = true;
    status.textContent = "Changing password...";
    try {
        const sessionResponse = await fetch("/api/auth/me", {cache: "no-store"});
        if (!sessionResponse.ok) throw new Error("Your session has expired. Sign in again.");
        const session = await sessionResponse.json();
        const response = await fetch("/api/auth/change-password", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-CSRF-Token": session.csrfToken
            },
            body: JSON.stringify({
                currentPassword: document.getElementById("currentPassword").value,
                newPassword
            })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "Could not change password.");
        form.reset();
        window.location.replace("/login.html?passwordChanged=1");
    } catch (error) {
        status.textContent = error.message || "Could not change password.";
    } finally {
        button.disabled = false;
    }
});

let renderedThresholds = "";
function renderPreferences() {
    const thresholds = JSON.stringify([loadThresholds(), WindSpeedUnits.getUnit(), TemperatureUnits.getUnit()]);
    if (renderedThresholds !== thresholds) {
        updateThresholdForm();
        renderedThresholds = thresholds;
    }
    windSpeedUnitSelect.value = WindSpeedUnits.getUnit();
    temperatureUnitSelect.value = TemperatureUnits.getUnit();
}
WeatherPreferences.ready.then(renderPreferences);
window.addEventListener("weatherpreferenceschange", renderPreferences);
