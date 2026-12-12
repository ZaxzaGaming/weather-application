const HISTORY_HOUR = 60 * 60 * 1000;
const HISTORY_MAX_SPEED = 60;
const HISTORY_SPEED_START = 225;
const HISTORY_SPEED_SWEEP = 270;
const historyForm = document.getElementById("historyForm");
const historyStationInput = document.getElementById("historyStation");
const historyInput = document.getElementById("historyDateTime");
const historyMessage = document.getElementById("historyMessage");
const historyReadings = [];
let historyStations = [];
let selectedHistorySample = null;
let selectedRequestedTime = null;

function localDateTimeValue(timestamp)
{
    const date = new Date(timestamp);
    const localDate = new Date(
        date.getTime() - date.getTimezoneOffset() * 60000
    );

    return localDate.toISOString().slice(0, 16);
}

function readingNumber(reading, field)
{
    const text = reading.querySelector(field)?.textContent?.trim();

    if(!text)
    {
        return null;
    }

    const value = Number(text);
    return Number.isFinite(value) ? value : null;
}

function formatNumber(value, digits = 1)
{
    return value === null ? "N/A" : value.toFixed(digits);
}

function circularAverage(values)
{
    if(!values.length)
    {
        return null;
    }

    const radians = values.map(value => value * Math.PI / 180);
    const sin = radians.reduce((sum, value) => sum + Math.sin(value), 0);
    const cos = radians.reduce((sum, value) => sum + Math.cos(value), 0);
    return (Math.atan2(sin, cos) * 180 / Math.PI + 360) % 360;
}

function makeSvgElement(name, attributes = {})
{
    const element = document.createElementNS("http://www.w3.org/2000/svg", name);

    Object.entries(attributes).forEach(([key, value]) => {
        element.setAttribute(key, value);
    });

    return element;
}

function drawDirectionTicks()
{
    const svg = document.getElementById("historyCompass");

    for(let degree = 0; degree < 360; degree += 5)
    {
        const major = degree % 30 === 0;
        const angle = (degree - 90) * Math.PI / 180;
        const start = major ? 108 : 106;
        const end = major ? 125 : 115;
        const line = makeSvgElement("line", {
            x1: 120 + Math.cos(angle) * start,
            y1: 120 + Math.sin(angle) * start,
            x2: 120 + Math.cos(angle) * end,
            y2: 120 + Math.sin(angle) * end,
            class: major ? "direction-major-tick" : "direction-minor-tick"
        });
        svg.appendChild(line);

        if(major)
        {
            const text = makeSvgElement("text", {
                x: 120 + Math.cos(angle) * 145,
                y: 120 + Math.sin(angle) * 145,
                class: "direction-label"
            });
            text.textContent = `${degree}°`;
            svg.appendChild(text);
        }
    }

    [
        {text: "N", degree: 0},
        {text: "E", degree: 90},
        {text: "S", degree: 180},
        {text: "W", degree: 270}
    ].forEach(cardinal => {
        const angle = (cardinal.degree - 90) * Math.PI / 180;
        const text = makeSvgElement("text", {
            x: 120 + Math.cos(angle) * 90,
            y: 120 + Math.sin(angle) * 90,
            class: "direction-cardinal"
        });
        text.textContent = cardinal.text;
        svg.appendChild(text);
    });
}

function drawSpeedTicks()
{
    const svg = document.getElementById("historySpeedGauge");

    svg.querySelectorAll(
        ".speed-major-tick, .speed-minor-tick, .speed-label"
    ).forEach(tick => tick.remove());

    for(let speed = 0; speed <= HISTORY_MAX_SPEED; speed += 1)
    {
        const angleDegrees = HISTORY_SPEED_START +
            speed / HISTORY_MAX_SPEED * HISTORY_SPEED_SWEEP;
        const angle = (angleDegrees - 90) * Math.PI / 180;
        const major = speed % 5 === 0;
        const start = major ? 108 : 106;
        const end = major ? 125 : 115;
        const line = makeSvgElement("line", {
            x1: 120 + Math.cos(angle) * start,
            y1: 120 + Math.sin(angle) * start,
            x2: 120 + Math.cos(angle) * end,
            y2: 120 + Math.sin(angle) * end,
            class: major ? "speed-major-tick" : "speed-minor-tick"
        });
        svg.appendChild(line);

        if(speed % 10 === 0)
        {
            const text = makeSvgElement("text", {
                x: 120 + Math.cos(angle) * 145,
                y: 120 + Math.sin(angle) * 145,
                class: "speed-label"
            });
            text.textContent = WindSpeedUnits.convert(speed).toFixed(0);
            svg.appendChild(text);
        }
    }
}

function readingsBefore(sample, duration)
{
    return historyReadings.filter(
        reading => reading.timestamp <= sample.timestamp &&
            reading.timestamp >= sample.timestamp - duration
    );
}

function setText(id, value)
{
    document.getElementById(id).textContent = value;
}

function themeColor(name)
{
    return getComputedStyle(document.documentElement)
        .getPropertyValue(name)
        .trim();
}

function drawHistoryChart(canvasId, points, selectedTime, direction = false)
{
    const canvas = document.getElementById(canvasId);
    const bounds = canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    const width = Math.max(bounds.width, 1);
    const height = Math.max(bounds.height, 1);

    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);

    const context = canvas.getContext("2d");
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.fillStyle = themeColor("--chart-background");
    context.fillRect(0, 0, width, height);

    const leftMargin = 40;
    const rightMargin = 20;
    const topMargin = 15;
    const bottomMargin = 35;
    const plotWidth = width - leftMargin - rightMargin;
    const plotHeight = height - topMargin - bottomMargin;
    const validPoints = points.filter(point => point.value !== null);

    if(validPoints.length < 2)
    {
        context.fillStyle = themeColor("--chart-text");
        context.font = "bold 20px Arial";
        context.textAlign = "center";
        context.textBaseline = "middle";
        context.fillText("WAITING FOR DATA", width / 2, height / 2);
        return;
    }

    let plottedPoints = validPoints;

    if(direction)
    {
        let offset = 0;
        let previous = null;
        plottedPoints = validPoints.map(point => {
            if(previous !== null)
            {
                const delta = point.value - previous;
                if(delta > 180) offset -= 360;
                if(delta < -180) offset += 360;
            }
            previous = point.value;
            return {...point, value: point.value + offset};
        });
    }
    else
    {
        plottedPoints = validPoints.map(point => ({
            ...point,
            value: WindSpeedUnits.convert(point.value)
        }));
    }

    const values = plottedPoints.map(point => point.value);
    let minValue;
    let maxValue;
    let range;

    if(direction)
    {
        minValue = Math.min(...values);
        maxValue = Math.max(...values);
        range = Math.max(20, maxValue - minValue);
    }
    else
    {
        minValue = Math.floor(Math.min(...values));
        maxValue = Math.ceil(Math.max(...values));
        if(maxValue - minValue < 10)
        {
            maxValue = minValue + 10;
        }
        range = maxValue - minValue;
    }

    const yFor = value => topMargin +
        (1 - (value - minValue) / range) * plotHeight;

    context.strokeStyle = themeColor("--chart-grid");
    context.lineWidth = 1;
    context.fillStyle = themeColor("--chart-text");
    context.font = "10px Arial";
    context.textAlign = "right";

    const steps = direction ? 4 : 5;
    for(let step = 0; step <= steps; step += 1)
    {
        const y = topMargin + (steps - step) / steps * plotHeight;
        context.beginPath();
        context.moveTo(leftMargin, y);
        context.lineTo(width - rightMargin, y);
        context.stroke();

        const value = minValue + range / steps * step;
        const label = direction
            ? `${((value % 360 + 360) % 360).toFixed(0)}°`
            : `${value.toFixed(0)} ${WindSpeedUnits.getLabel()}`;
        context.fillText(label, leftMargin - 8, y + 4);
    }

    context.beginPath();
    context.moveTo(leftMargin, topMargin);
    context.lineTo(leftMargin, height - bottomMargin);
    context.stroke();

    context.textAlign = "center";
    for(let minutes = 60; minutes >= 0; minutes -= 10)
    {
        const x = leftMargin + (60 - minutes) / 60 * plotWidth;
        context.beginPath();
        context.moveTo(x, topMargin);
        context.lineTo(x, height - bottomMargin);
        context.stroke();

        const label = new Date(selectedTime - minutes * 60 * 1000)
            .toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
        context.fillStyle = themeColor("--chart-text");
        context.fillText(label, x, height - 10);
    }

    const lineColor = themeColor(
        direction
            ? "--chart-series-direction"
            : "--chart-series-speed"
    );
    context.strokeStyle = lineColor;
    context.lineWidth = 1;
    context.beginPath();

    plottedPoints.forEach((point, index) => {
        const age = (selectedTime - point.timestamp) / HISTORY_HOUR;
        const x = leftMargin + (1 - age) * plotWidth;
        const y = yFor(point.value);
        if(index === 0) context.moveTo(x, y);
        else context.lineTo(x, y);
    });
    context.stroke();

    const last = plottedPoints[plottedPoints.length - 1];
    context.fillStyle = direction
        ? "#ffffff"
        : themeColor("--main-text");
    context.beginPath();
    context.arc(width - rightMargin, yFor(last.value), 4, 0, Math.PI * 2);
    context.fill();
}

const STATUS_ICON_PATHS = {
    ok: '<circle cx="12" cy="12" r="10"/><path d="M7.5 12.5l3 3 6-6.5"/>',
    warning: '<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.5"/>',
    danger: '<path d="M8 2h8l6 6v8l-6 6H8l-6-6V8z"/><path d="M12 7v6M12 16.5v.5"/>'
};

function createStatusIcon(kind)
{
    const icon = document.createElement("span");
    icon.className = `status-icon status-icon-${kind}`;
    icon.setAttribute("aria-hidden", "true");
    icon.innerHTML =
        `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${STATUS_ICON_PATHS[kind]}</svg>`;
    return icon;
}

function createEmptyState(text)
{
    const empty = document.createElement("div");
    empty.className = "alert-empty";
    empty.append(createStatusIcon("ok"), document.createTextNode(text));
    return empty;
}

function createStatusRow(rowClass, kind, title, detail, time)
{
    const row = document.createElement("div");
    row.className = rowClass;
    const body = document.createElement("div");
    body.className = "alert-body";
    const strong = document.createElement("strong");
    strong.textContent = title;
    const span = document.createElement("span");
    span.className = "alert-detail";
    span.textContent = detail;
    body.append(strong, span);
    const timeLabel = document.createElement("span");
    timeLabel.className = "alert-time";
    timeLabel.textContent = time;
    row.append(createStatusIcon(kind), body, timeLabel);
    return row;
}

function updateHistoryBadges(levels)
{
    const labels = {
        lost: ["danger", "No data"],
        danger: ["danger", "Dangerous"],
        warning: ["warning", "Warning"],
        ok: ["ok", "Normal"]
    };
    document.querySelectorAll(".history-readings .sensor-reading[data-sensor]").forEach(tile => {
        const state = levels[tile.dataset.sensor] || "lost";
        let badge = tile.querySelector(".reading-badge");
        if(!badge)
        {
            badge = document.createElement("span");
            badge.className = "reading-badge";
            tile.querySelector("h3")?.after(badge);
        }
        const [icon, label] = labels[state];
        badge.title = label;
        badge.setAttribute("role", "img");
        badge.setAttribute("aria-label", label);
        badge.replaceChildren(createStatusIcon(icon));
        tile.classList.remove("reading-lost", "reading-danger", "reading-warning", "reading-ok");
        tile.classList.add(`reading-${state}`);
    });
}

function renderHistoricalAlerts(sample, station)
{
    const thresholds = WeatherPreferences.get().thresholds;

    const configs = [
        {label: "Wind Speed", value: sample.windSpeed, warning: thresholds.windSpeedWarning, danger: thresholds.windSpeedDanger, unit: "kts"},
        {label: "Electric Field", value: sample.electricField, warning: thresholds.electricFieldWarning, danger: thresholds.electricFieldDanger, unit: "kV/m"},
        {label: "Humidity", value: sample.humidity, warning: thresholds.humidityWarning, danger: thresholds.humidityDanger, unit: "%"},
        {label: "Temperature", value: sample.temperature, warning: thresholds.temperatureWarning, danger: thresholds.temperatureDanger, unit: "°C"},
        {label: "Pressure", value: sample.pressure, warning: thresholds.pressureWarning, danger: thresholds.pressureDanger, unit: "hPa", inverse: true}
    ];
    const alerts = [];
    const levels = {};
    const capabilities = new Set(station.capabilities || []);

    configs.forEach(config => {
        const sensorId = {
            "Wind Speed": "windSpeed",
            "Electric Field": "electricField",
            "Humidity": "humidity",
            "Temperature": "temperature",
            "Pressure": "pressure"
        }[config.label];
        if(!capabilities.has(sensorId)) return;
        if(config.value === null) return;
        const dangerous = config.inverse
            ? config.value <= config.danger
            : config.value >= config.danger;
        const warning = config.inverse
            ? config.value <= config.warning
            : config.value >= config.warning;
        levels[sensorId] = dangerous ? "danger" : warning ? "warning" : "ok";

        if(dangerous || warning)
        {
            alerts.push({
                label: config.label,
                value: config.value,
                unit: config.unit,
                sensorId,
                threshold: dangerous ? config.danger : config.warning,
                level: dangerous ? "DANGEROUS" : "WARNING"
            });
        }
    });

    const container = document.getElementById("historyAlerts");
    updateHistoryBadges(levels);
    container.replaceChildren();

    if(!alerts.length)
    {
        container.appendChild(createEmptyState("No alerts at this reading"));
        return;
    }

    const sampleTime = new Date(sample.timestamp).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit"
    });
    const format = (sensorId, value, unit) =>
        sensorId === "windSpeed"
            ? WindSpeedUnits.format(value)
            : sensorId === "temperature"
            ? TemperatureUnits.format(value)
            : `${Number(value).toFixed(1)}${unit}`;

    alerts.forEach(alert => {
        const kind = alert.level === "DANGEROUS" ? "danger" : "warning";
        container.appendChild(createStatusRow(
            `alert-row alert-${kind}`,
            kind,
            `${alert.label} · ${alert.level}`,
            `${format(alert.sensorId, alert.value, alert.unit)} (threshold ${format(alert.sensorId, alert.threshold, alert.unit)})`,
            sampleTime
        ));
    });
}

function renderHistoricalEvents(events)
{
    const container = document.getElementById("historyEvents");
    container.replaceChildren();

    if(!events.length)
    {
        container.appendChild(createEmptyState("No station or alert transitions in this interval"));
        return;
    }

    events.forEach(event => {
        const type = String(event.event_type || "EVENT").toUpperCase();
        const isDanger = event.severity === "DANGEROUS" ||
            ["SENSOR_LOSS", "STATION_OFFLINE", "ALERT_ESCALATED"].includes(type);
        const isRecovery = ["SENSOR_RESTORED", "STATION_ONLINE", "STATION_RECOVERED", "ALERT_CLEARED"].includes(type);
        const severityClass = isDanger ? "alert-danger" : isRecovery ? "alert-ok" : "alert-warning";
        const kind = isDanger ? "danger" : isRecovery ? "ok" : "warning";

        const stationName = id =>
            historyStations.find(item => item.stationId === id)?.name || String(id || "Station");
        const label = event.sensor_id === "station"
            ? stationName(event.station_id)
            : String(event.sensor_id || "Sensor");
        const eventText = type.replaceAll("_", " ");
        const timeText = new Date(event.timestamp).toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit"
        });
        container.appendChild(createStatusRow(
            `sensor-event-row ${severityClass}`,
            kind,
            label,
            eventText,
            timeText
        ));
    });
}

function renderSample(sample, requestedTime, station)
{
    applyHistoryCapabilities(station);
    const selected = new Date(sample.timestamp);
    const sampleTime = selected.getTime();
    const directionWindow = readingsBefore(sample, HISTORY_HOUR);
    const oneMinute = readingsBefore(sample, 60 * 1000);
    const tenMinutes = readingsBefore(sample, 10 * 60 * 1000);
    const directionAverage = circularAverage(oneMinute.map(item => item.windDirection).filter(value => value !== null));
    const directionAverage10 = circularAverage(tenMinutes.map(item => item.windDirection).filter(value => value !== null));
    const speedAverage = oneMinute.map(item => item.windSpeed).filter(value => value !== null);
    const speedAverage10 = tenMinutes.map(item => item.windSpeed).filter(value => value !== null);

    setText("selectedTimestamp", `${station.name} · nearest saved reading: ${selected.toLocaleString()} (selected ${new Date(requestedTime).toLocaleString()})`);
    setText("historyDirectionValue", sample.windDirection === null ? "N/A" : `${Math.round(sample.windDirection)}°`);
    setText("historySpeedValue", sample.windSpeed === null ? "N/A" : WindSpeedUnits.format(sample.windSpeed));
    setText("historyField", sample.electricField === null ? "N/A" : `${sample.electricField.toFixed(1)} kV/m`);
    setText("historyTemperature", sample.temperature === null ? "N/A" : TemperatureUnits.format(sample.temperature));
    setText("historyHumidity", sample.humidity === null ? "N/A" : `${sample.humidity.toFixed(1)} %`);
    setText("historyPressure", sample.pressure === null ? "N/A" : `${sample.pressure.toFixed(1)} hPa`);
    setText("historyDirectionAvg1", directionAverage === null ? "N/A" : `${Math.round(directionAverage)}°`);
    setText("historyDirectionAvg10", directionAverage10 === null ? "N/A" : `${Math.round(directionAverage10)}°`);
    setText("historySpeedAvg1", speedAverage.length ? WindSpeedUnits.format(speedAverage.reduce((sum, value) => sum + value, 0) / speedAverage.length) : "N/A");
    setText("historySpeedAvg10", speedAverage10.length ? WindSpeedUnits.format(speedAverage10.reduce((sum, value) => sum + value, 0) / speedAverage10.length) : "N/A");

    [
        {readings: oneMinute, speedId: "historySpeedGust1", directionId: "historyDirectionGust1"},
        {readings: tenMinutes, speedId: "historySpeedGust10", directionId: "historyDirectionGust10"}
    ].forEach(item => {
        const peak = item.readings.reduce(
            (best, reading) => reading.windSpeed !== null && (!best || reading.windSpeed > best.windSpeed) ? reading : best,
            null
        );
        setText(item.speedId, peak ? WindSpeedUnits.format(peak.windSpeed) : "N/A");
        setText(item.directionId, peak && peak.windDirection !== null ? `${Math.round(peak.windDirection)}°` : "N/A");
    });
    if(sample.windDirection !== null)
    {
        document.getElementById("historyDirectionNeedle").style.transform = `rotate(${sample.windDirection}deg)`;
    }
    if(sample.windSpeed !== null)
    {
        const angle = HISTORY_SPEED_START + sample.windSpeed / HISTORY_MAX_SPEED * HISTORY_SPEED_SWEEP;
        document.getElementById("historySpeedNeedle").style.transform = `rotate(${angle}deg)`;
    }

    const directionPoints = directionWindow.map(reading => ({timestamp: reading.timestamp, value: reading.windDirection}));
    const speedPoints = directionWindow.map(reading => ({timestamp: reading.timestamp, value: reading.windSpeed}));
    const rangeLabel = `Previous hour ending ${selected.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"})}`;
    setText("directionChartTitle", rangeLabel);
    setText("speedChartTitle", rangeLabel);
    drawHistoryChart("historyDirectionChart", directionPoints, sampleTime, true);
    drawHistoryChart("historySpeedChart", speedPoints, sampleTime);
    renderHistoricalAlerts(sample, station);
}

function applyHistoryCapabilities(station)
{
    const capabilities = new Set(station.capabilities || []);

    document.querySelectorAll("[data-sensor]").forEach(element => {
        element.hidden = !capabilities.has(element.dataset.sensor);
    });

    document.querySelectorAll("[data-sensor-group]").forEach(group => {
        group.hidden = !group.querySelector("[data-sensor]:not([hidden])");
    });
}

function renderNoHistoryData(station)
{
    applyHistoryCapabilities(station);
    historyReadings.length = 0;
    selectedHistorySample = null;
    selectedRequestedTime = null;
    setText("selectedTimestamp", `${station.name} · no historical readings yet.`);

    [
        "historyDirectionValue",
        "historySpeedValue",
        "historyField",
        "historyTemperature",
        "historyHumidity",
        "historyPressure",
        "historyDirectionAvg1",
        "historyDirectionAvg10",
        "historySpeedAvg1",
        "historySpeedAvg10",
        "historySpeedGust1",
        "historySpeedGust10",
        "historyDirectionGust1",
        "historyDirectionGust10"
    ].forEach(id => setText(id, "N/A"));

    setText("directionChartTitle", "No saved trend data");
    setText("speedChartTitle", "No saved trend data");
    drawHistoryChart("historyDirectionChart", [], Date.now(), true);
    drawHistoryChart("historySpeedChart", [], Date.now());
    document.getElementById("historyAlerts").textContent = "No historical reading to evaluate.";
    renderHistoricalEvents([]);
    historyMessage.textContent = "No readings have been recorded for this station yet.";
}

async function handleHistorySubmit(event)
{
    event.preventDefault();
    const requestedTime = new Date(historyInput.value).getTime();
    const stationId = historyStationInput.value;
    const station = historyStations.find(item => item.stationId === stationId);

    if(!Number.isFinite(requestedTime) || !stationId || !station)
    {
        historyMessage.textContent = "Choose a valid date and time.";
        return;
    }

    if(!station.firstSeen || !station.lastSeen)
    {
        renderNoHistoryData(station);
        return;
    }

    historyMessage.textContent = "Loading historical reading...";

    try
    {
        const nearestUrl = new URL("/api/history/nearest", window.location.href);
        nearestUrl.searchParams.set("stationId", stationId);
        nearestUrl.searchParams.set("timestamp", new Date(requestedTime).toISOString());

        const nearestResponse = await fetch(nearestUrl, {cache: "no-store"});
        if(!nearestResponse.ok)
        {
            throw new Error(`Nearest reading request failed: ${nearestResponse.status}`);
        }

        const nearestPayload = await nearestResponse.json();
        const sample = {
            ...nearestPayload.reading,
            timestamp: new Date(nearestPayload.reading.timestamp).getTime()
        };

        const rangeUrl = new URL("/api/history", window.location.href);
        rangeUrl.searchParams.set("stationId", stationId);
        rangeUrl.searchParams.set("start", new Date(sample.timestamp - HISTORY_HOUR).toISOString());
        rangeUrl.searchParams.set("end", new Date(sample.timestamp).toISOString());
        rangeUrl.searchParams.set("limit", "5000");

        const rangeResponse = await fetch(rangeUrl, {cache: "no-store"});
        if(!rangeResponse.ok)
        {
            throw new Error(`History range request failed: ${rangeResponse.status}`);
        }

        const rangePayload = await rangeResponse.json();
        historyReadings.length = 0;
        rangePayload.readings.forEach(reading => {
            historyReadings.push({
                ...reading,
                timestamp: new Date(reading.timestamp).getTime()
            });
        });

        const eventsUrl = new URL("/api/events", window.location.href);
        eventsUrl.searchParams.set("stationId", stationId);
        eventsUrl.searchParams.set("start", new Date(sample.timestamp - HISTORY_HOUR).toISOString());
        eventsUrl.searchParams.set("end", new Date(sample.timestamp).toISOString());
        eventsUrl.searchParams.set("limit", "1000");
        eventsUrl.searchParams.set("order", "asc");

        const eventsResponse = await fetch(eventsUrl, {cache: "no-store"});
        if(!eventsResponse.ok)
        {
            throw new Error(`Event range request failed: ${eventsResponse.status}`);
        }
        const eventsPayload = await eventsResponse.json();

        selectedHistorySample = sample;
        selectedRequestedTime = requestedTime;
        renderSample(sample, requestedTime, station);
        renderHistoricalEvents(eventsPayload.events || []);
        historyMessage.textContent = "Historical reading loaded.";
    }
    catch(error)
    {
        console.error("History query failed", error);
        historyMessage.textContent = "History data is unavailable for this station.";
        document.getElementById("historyEvents").textContent = "Station events are unavailable.";
    }
}

/*
Limit the station choices for viewers to the locations that
appear in the dashboard layouts they can see. Administrators
keep the full list.
*/
async function layoutStationFilter(access)
{
    if(access === "admin")
    {
        return null;
    }
    try
    {
        const response = await fetch("/api/dashboard-layout", {cache: "no-store"});
        if(!response.ok) return null;
        const state = await response.json();
        const stationIds = new Set();
        let usesDefaultStation = false;
        Object.values(state.layouts || {}).forEach(layout => {
            (layout.widgets || []).forEach(widget => {
                if(widget.station)
                {
                    stationIds.add(widget.station);
                }
                else
                {
                    usesDefaultStation = true;
                }
            });
        });
        if(!stationIds.size && !usesDefaultStation)
        {
            return null;
        }
        return {stationIds, usesDefaultStation};
    }
    catch(error)
    {
        console.error("Layout station filter failed", error);
        return null;
    }
}

function applyLayoutStationFilter(stations, filter)
{
    if(!filter)
    {
        return stations;
    }
    const filtered = stations.filter((station, index) =>
        filter.stationIds.has(station.stationId) ||
        (filter.usesDefaultStation && index === 0)
    );
    return filtered.length ? filtered : stations;
}

async function loadHistory()
{
    try
    {
        const response = await fetch(`/api/stations?t=${Date.now()}`, {cache: "no-store"});
        if(!response.ok) throw new Error(`Station request failed: ${response.status}`);

        const payload = await response.json();
        historyStations = Array.isArray(payload.stations)
            ? payload.stations.filter(station => station.enabled !== false)
            : [];
        historyStations = applyLayoutStationFilter(
            historyStations,
            await layoutStationFilter(payload.access)
        );

        historyStationInput.replaceChildren();
        historyStations.forEach(station => {
            const option = document.createElement("option");
            option.value = station.stationId;
            option.textContent = station.name;
            historyStationInput.appendChild(option);
        });

        if(!historyStations.length)
        {
            historyMessage.textContent = "No saved station readings are available.";
            return;
        }

        const station = historyStations.find(item => item.firstSeen && item.lastSeen) || historyStations[0];
        historyStationInput.value = station.stationId;
        applyHistoryCapabilities(station);

        if(!station.firstSeen || !station.lastSeen)
        {
            historyInput.removeAttribute("min");
            historyInput.removeAttribute("max");
            historyInput.value = "";
            renderNoHistoryData(station);
            return;
        }

        historyInput.min = localDateTimeValue(new Date(station.firstSeen).getTime());
        historyInput.max = localDateTimeValue(new Date(station.lastSeen).getTime());
        historyInput.value = historyInput.max;
        historyForm.requestSubmit();
    }
    catch(error)
    {
        console.error("History load failed", error);
        historyMessage.textContent = "History data is unavailable.";
    }
}

historyForm.addEventListener("submit", handleHistorySubmit);
historyStationInput.addEventListener("change", () => {
    const station = historyStations.find(item => item.stationId === historyStationInput.value);
    if(!station) return;

    applyHistoryCapabilities(station);
    if(!station.firstSeen || !station.lastSeen)
    {
        historyInput.removeAttribute("min");
        historyInput.removeAttribute("max");
        historyInput.value = "";
        renderNoHistoryData(station);
        return;
    }

    historyInput.min = localDateTimeValue(new Date(station.firstSeen).getTime());
    historyInput.max = localDateTimeValue(new Date(station.lastSeen).getTime());
    historyInput.value = historyInput.max;
    historyForm.requestSubmit();
});
window.addEventListener("resize", () => {
    if(selectedHistorySample && selectedRequestedTime !== null)
    {
        const station = historyStations.find(item => item.stationId === historyStationInput.value);
        if(station)
        {
            renderSample(selectedHistorySample, selectedRequestedTime, station);
        }
    }
});

drawDirectionTicks();
drawSpeedTicks();
setText("historySpeedValue", `-- ${WindSpeedUnits.getLabel()}`);
WeatherPreferences.ready.then(loadHistory);

window.addEventListener("weatherpreferenceschange", () => {
    drawSpeedTicks();
    if(selectedHistorySample && selectedRequestedTime !== null)
    {
        const station = historyStations.find(item => item.stationId === historyStationInput.value);
        if(station)
        {
            renderSample(selectedHistorySample, selectedRequestedTime, station);
        }
    }
});
