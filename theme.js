(function () {
    let notification;
    let notificationTimer;

    function initializeNotification() {
        if (notification) return;
        const region = document.createElement("div");
        region.setAttribute("role", "status");
        region.setAttribute("aria-live", "polite");
        notification = document.createElement("div");
        notification.className = "app-notification";
        notification.hidden = true;
        region.appendChild(notification);
        document.body.appendChild(region);
    }

    function clearNotification() {
        clearTimeout(notificationTimer);
        if (notification) {
            notification.hidden = true;
            notification.textContent = "";
        }
    }

    window.WeatherNotification = Object.freeze({
        clear: clearNotification,
        show(message, inlineStatus) {
            initializeNotification();
            clearNotification();
            if (inlineStatus) inlineStatus.textContent = "";
            notification.hidden = false;
            notification.textContent = message;
            notificationTimer = setTimeout(clearNotification, 4000);
        }
    });
    document.addEventListener("DOMContentLoaded", initializeNotification, {once: true});

    const defaults = {
        theme: "signal",
        windSpeedUnit: "kts",
        temperatureUnit: "c",
        thresholds: {
            windSpeedWarning: 40, windSpeedDanger: 50,
            electricFieldWarning: 8, electricFieldDanger: 15,
            humidityWarning: 90, humidityDanger: 95,
            pressureWarning: 1000, pressureDanger: 990,
            temperatureWarning: 30, temperatureDanger: 35
        }
    };
    let preferences = structuredClone(defaults);
    let csrfToken = "";
    let loaded = false;
    let saveQueue = Promise.resolve();
    let revision = 0;

    function showError(error) {
        console.error("Account preferences unavailable", error);
        const notify = () => {
            let notice = document.getElementById("accountPreferencesError");
            if (!notice) {
                notice = document.createElement("p");
                notice.id = "accountPreferencesError";
                notice.setAttribute("role", "alert");
                document.body.prepend(notice);
            }
            notice.textContent = "Could not load account preferences. Defaults are displayed; reload to retry.";
        };
        if (document.body) notify();
        else document.addEventListener("DOMContentLoaded", notify, {once: true});
    }

    function apply(value) {
        const changed = JSON.stringify(value) !== JSON.stringify(preferences);
        preferences = value;
        document.documentElement.dataset.theme = value.theme;
        if (changed) window.dispatchEvent(new Event("weatherpreferenceschange"));
    }

    async function refresh() {
        const requestedRevision = revision;
        const response = await fetch("/api/preferences", {cache: "no-store"});
        if (response.status === 401) {
            window.location.replace("/login.html");
            throw new Error("Your session has expired. Sign in again.");
        }
        if (!response.ok) throw new Error(`Preference request failed: ${response.status}`);
        const payload = await response.json();
        if (requestedRevision !== revision) return;
        apply(payload.preferences);
        loaded = true;
    }

    const ready = refresh().catch(showError);
    window.WeatherPreferences = Object.freeze({
        ready,
        get: () => structuredClone(preferences),
        defaults: () => structuredClone(defaults),
        save(patch) {
            const operation = saveQueue.then(async () => {
                await ready;
                if (!loaded) throw new Error("Reload the page before saving preferences.");
                revision++;
                if (!csrfToken) {
                    const response = await fetch("/api/auth/me", {cache: "no-store"});
                    if (!response.ok) throw new Error("Your session has expired. Sign in again.");
                    csrfToken = (await response.json()).csrfToken;
                }
                const response = await fetch("/api/preferences", {
                    method: "PUT",
                    headers: {"Content-Type": "application/json", "X-CSRF-Token": csrfToken},
                    body: JSON.stringify(patch)
                });
                const payload = await response.json();
                if (!response.ok) throw new Error(payload.error || "Could not save preferences.");
                revision++;
                apply(payload.preferences);
            });
            saveQueue = operation.catch(error => console.error("Preference save failed", error));
            return operation;
        }
    });
    document.documentElement.dataset.theme = defaults.theme;

    document.addEventListener("DOMContentLoaded", async () => {
        await ready;
        const selector = document.getElementById("themeSelect");
        const preview = document.getElementById("themePreview");
        function renderTheme() {
            if (selector) selector.value = preferences.theme;
            if (!preview) return;
            const styles = getComputedStyle(document.documentElement);
            const colors = ["--background-color", "--widget-color", "--accent-color", "--accent-secondary", "--main-text"];
            [...preview.children].forEach((swatch, index) => {
                swatch.style.backgroundColor = styles.getPropertyValue(colors[index]).trim();
            });
        }
        window.addEventListener("weatherpreferenceschange", renderTheme);
        renderTheme();
        if (selector) selector.addEventListener("change", async () => {
            selector.disabled = true;
            window.WeatherNotification.clear();
            try {
                await window.WeatherPreferences.save({theme: selector.value});
                window.WeatherNotification.show(
                    "Theme saved to your account.", document.getElementById("preferencesStatus")
                );
            } catch (error) {
                document.getElementById("preferencesStatus").textContent = error.message;
                renderTheme();
            } finally {
                selector.disabled = false;
            }
        });
        setInterval(() => {
            if (!document.hidden && loaded) refresh().catch(showError);
        }, 30000);
        document.addEventListener("visibilitychange", () => {
            if (!document.hidden && loaded) refresh().catch(showError);
        });
    });
})();
