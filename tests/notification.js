function testNotification() {
    const originalSetTimeout = window.setTimeout;
    const originalClearTimeout = window.clearTimeout;
    const timers = new Map();
    let nextTimer = 0;
    let assertions = 0;

    function equal(actual, expected) {
        if(actual !== expected) {
            throw new Error(`Expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
        }
        assertions++;
    }

    window.setTimeout = (callback, delay) => {
        equal(delay, 4000);
        const id = ++nextTimer;
        timers.set(id, callback);
        return id;
    };
    window.clearTimeout = id => timers.delete(id);
    try {
        const status = document.getElementById("inlineStatus");
        WeatherNotification.show("First save", status);
        const notification = document.querySelector(".app-notification");
        equal(status.textContent, "");
        equal(notification.hidden, false);
        equal(notification.textContent, "First save");
        equal(notification.parentElement.getAttribute("aria-live"), "polite");
        equal(getComputedStyle(notification).position, "fixed");

        WeatherNotification.show("Second save");
        equal(timers.size, 1);
        equal(notification.textContent, "Second save");
        const expire = timers.get(nextTimer);
        timers.delete(nextTimer);
        expire();
        equal(notification.hidden, true);
        equal(notification.textContent, "");

        WeatherNotification.show("Third save");
        WeatherNotification.clear();
        equal(timers.size, 0);
        equal(notification.hidden, true);
        return assertions;
    } finally {
        window.setTimeout = originalSetTimeout;
        window.clearTimeout = originalClearTimeout;
        WeatherNotification.clear();
    }
}

try {
    document.getElementById("result").textContent = `PASS: ${testNotification()} assertions`;
} catch(error) {
    document.getElementById("result").textContent = `FAIL: ${error.message}`;
    throw error;
}
