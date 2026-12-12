console.log(
    "APP VERSION 3"
);

/*
==================================================
CONFIGURATION
==================================================
*/

const MAX_WIND_SPEED = 60;

const ONE_MINUTE = 60;
const TEN_MINUTES = 600;
const ONE_HOUR = 3600;

const WIND_DIAL_START = 225;
const WIND_DIAL_SWEEP = 270;

const LAYOUT_CHOICE_KEY = "weatherLayoutChoice";

function getAlertThresholds()
{
    return WeatherPreferences.get().thresholds;
}

function evaluateAlertLevel(sensor, value)
{
    const thresholds = getAlertThresholds();

    switch(sensor)
    {
        case "windSpeed":
            if(value >= thresholds.windSpeedDanger) return "DANGEROUS";
            if(value >= thresholds.windSpeedWarning) return "WARNING";
            break;

        case "electricField":
            if(value >= thresholds.electricFieldDanger) return "DANGEROUS";
            if(value >= thresholds.electricFieldWarning) return "WARNING";
            break;

        case "humidity":
            if(value >= thresholds.humidityDanger) return "DANGEROUS";
            if(value >= thresholds.humidityWarning) return "WARNING";
            break;

        case "pressure":
            if(value <= thresholds.pressureDanger) return "DANGEROUS";
            if(value <= thresholds.pressureWarning) return "WARNING";
            break;

        case "temperature":
            if(value >= thresholds.temperatureDanger) return "DANGEROUS";
            if(value >= thresholds.temperatureWarning) return "WARNING";
            break;

        default:
            return "NORMAL";
    }

    return "NORMAL";
}

/*
==================================================
STATION DATA
==================================================
Each station used by the active layout keeps its own
reading history and chart buffers, so widgets bound to
different locations can live side by side.
*/

let dashboardStations = [];
let dashboardAccessRole = "admin";
let dashboardCsrfToken = "";

const stationData = new Map();

function stationBuffers(stationId)
{
    if(!stationData.has(stationId))
    {
        stationData.set(stationId, {
            directionHistory: [],
            speedHistory: [],
            directionChartData: [],
            speedChartData: [],
            lastChartDirection: null,
            chartOffset: 0,
            lastDirectionUpdate: 0,
            lastSpeedUpdate: 0,
            lastReadingTimestamp: null,
            historyLoaded: false,
            latest: null,
            activeAlerts: null
        });
    }
    return stationData.get(stationId);
}

function findStation(stationId)
{
    return dashboardStations.find(
        station => station.stationId === stationId
    ) || null;
}

function defaultStationId()
{
    return dashboardStations[0]?.stationId || "";
}

/*
A widget bound to "" follows the first available location.
A widget bound to a station that is gone returns null so the
widget can show that its location is unavailable.
*/
function resolveStationId(rawStationId)
{
    if(!rawStationId)
    {
        return defaultStationId() || null;
    }
    return findStation(rawStationId) ? rawStationId : null;
}

/*
==================================================
WIDGET TYPES AND INSTANCES
==================================================
*/

const WIDGET_TYPES = {
    "wind-direction": {
        label: "Wind Direction",
        stationBound: true
    },
    "wind-direction-trend": {
        label: "Wind Direction Trend",
        stationBound: true
    },
    "wind-speed": {
        label: "Wind Speed",
        stationBound: true
    },
    "wind-speed-trend": {
        label: "Wind Speed Trend",
        stationBound: true
    },
    "environmental": {
        label: "Environmental Readings",
        stationBound: true
    },
    "active-alerts": {
        label: "Active Alerts",
        stationBound: true
    },
    "station-overview": {
        label: "All Locations",
        stationBound: false
    },
    "station-health": {
        label: "Station Health",
        stationBound: false
    },
    "sensor-events": {
        label: "Sensor Events",
        stationBound: true
    }
};

let widgetInstances = [];

function el(inst, name)
{
    return inst.root.querySelector(`[data-el="${name}"]`);
}

function instanceStationId(inst)
{
    return resolveStationId(inst.stationId);
}

function instanceStation(inst)
{
    const stationId = instanceStationId(inst);
    return stationId === null ? null : findStation(stationId);
}

function instancesOfType(type)
{
    return widgetInstances.filter(inst => inst.type === type);
}

function instanceVisible(inst)
{
    return inst.root.offsetParent !== null;
}

function boundStationIds()
{
    const ids = new Set();
    widgetInstances.forEach(inst => {
        if(!WIDGET_TYPES[inst.type]?.stationBound)
        {
            return;
        }
        const stationId = instanceStationId(inst);
        if(stationId !== null)
        {
            ids.add(stationId);
        }
    });
    return [...ids];
}

/*
==================================================
UTILITIES
==================================================
*/

function cssVar(name)
{
    return getComputedStyle(
        document.documentElement
    ).getPropertyValue(name).trim();
}

function parseXmlSafely(xmlText, label = "XML")
{
    const parser = new DOMParser();
    const xml = parser.parseFromString(xmlText, "application/xml");
    const parserError =
        xml.querySelector("parsererror") ||
        xml.getElementsByTagName("parsererror")[0];
    if(parserError)
    {
        console.error(`${label} parse failed`, parserError.textContent);
        return null;
    }
    return xml;
}

function getXmlText(xml, selectors, fallback = "0")
{
    const candidates = Array.isArray(selectors) ? selectors : [selectors];
    for(const selector of candidates)
    {
        const element = xml.querySelector(selector);
        if(element && element.textContent)
        {
            const text = element.textContent.trim();
            if(text)
            {
                return text;
            }
        }
    }
    return fallback;
}

function sensorValueMissing(xml, selectors)
{
    const candidates = Array.isArray(selectors) ? selectors : [selectors];
    return !candidates.some(selector => {
        const text = xml.querySelector(selector)?.textContent?.trim();
        return text && Number.isFinite(Number(text));
    });
}

function formatAlertTimestamp(rawTime)
{
    if(!rawTime)
    {
        return "--:--:--";
    }
    const time = new Date(rawTime);
    if(Number.isNaN(time.getTime()))
    {
        return "--:--:--";
    }
    return time.toLocaleTimeString(
        [],
        {hour: "2-digit", minute: "2-digit", second: "2-digit"}
    );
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

function sensorLostEl(element)
{
    if(!element)
    {
        return;
    }
    const visualTarget =
        element.classList.contains("small-value")
            ? element
            : element.closest(".widget") || element;
    visualTarget.classList.add("sensor-lost");
    element.textContent = "N/A";
}

function sensorOKEl(element)
{
    if(!element)
    {
        return;
    }
    const visualTarget =
        element.classList.contains("small-value")
            ? element
            : element.closest(".widget") || element;
    visualTarget.classList.remove("sensor-lost");
}

/*
==================================================
COMPASS AND SPEED DIAL TICKS
==================================================
*/

function createCompassTicks(svg)
{
    if(!svg) return;

    for(let deg = 0; deg < 360; deg += 5)
    {
        const major = deg % 30 === 0;
        const angle = (deg - 90) * Math.PI / 180;
        const start = major ? 108 : 106;
        const end = major ? 125 : 115;

        const tick = document.createElementNS("http://www.w3.org/2000/svg", "line");
        tick.setAttribute("x1", 120 + Math.cos(angle) * start);
        tick.setAttribute("y1", 120 + Math.sin(angle) * start);
        tick.setAttribute("x2", 120 + Math.cos(angle) * end);
        tick.setAttribute("y2", 120 + Math.sin(angle) * end);
        tick.setAttribute(
            "class",
            major ? "direction-major-tick" : "direction-minor-tick"
        );
        svg.appendChild(tick);

        if(major)
        {
            const radius = 145;
            const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
            label.setAttribute("class", "direction-label");
            label.setAttribute("x", 120 + Math.cos(angle) * radius);
            label.setAttribute("y", 120 + Math.sin(angle) * radius);
            label.textContent = deg + "°";
            svg.appendChild(label);
        }
    }

    const cardinals = [
        {text: "N", deg: 0},
        {text: "E", deg: 90},
        {text: "S", deg: 180},
        {text: "W", deg: 270}
    ];

    cardinals.forEach(cardinal => {
        const angle = (cardinal.deg - 90) * Math.PI / 180;
        const radius = 90;
        const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
        label.setAttribute("x", 120 + Math.cos(angle) * radius);
        label.setAttribute("y", 120 + Math.sin(angle) * radius);
        label.setAttribute("class", "direction-cardinal");
        label.textContent = cardinal.text;
        svg.appendChild(label);
    });
}

function createWindTicks(svg)
{
    if(!svg) return;

    svg.querySelectorAll(
        ".speed-major-tick, .speed-minor-tick, .speed-label"
    ).forEach(tick => tick.remove());

    for(let speed = 0; speed <= MAX_WIND_SPEED; speed++)
    {
        const angleDeg =
            WIND_DIAL_START +
            (speed / MAX_WIND_SPEED) * WIND_DIAL_SWEEP;
        const angle = (angleDeg - 90) * Math.PI / 180;
        const major = speed % 5 === 0;
        const start = major ? 108 : 106;
        const end = major ? 125 : 115;

        const tick = document.createElementNS("http://www.w3.org/2000/svg", "line");
        tick.setAttribute("x1", 120 + Math.cos(angle) * start);
        tick.setAttribute("y1", 120 + Math.sin(angle) * start);
        tick.setAttribute("x2", 120 + Math.cos(angle) * end);
        tick.setAttribute("y2", 120 + Math.sin(angle) * end);
        tick.setAttribute(
            "class",
            major ? "speed-major-tick" : "speed-minor-tick"
        );
        svg.appendChild(tick);

        if(speed % 10 === 0)
        {
            const radius = 145;
            const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
            label.setAttribute("class", "speed-label");
            label.setAttribute("x", 120 + Math.cos(angle) * radius);
            label.setAttribute("y", 120 + Math.sin(angle) * radius);
            label.textContent = WindSpeedUnits.convert(speed).toFixed(0);
            svg.appendChild(label);
        }
    }
}

/*
==================================================
AVERAGING
==================================================
*/

function calculateAverageBearing(bearings)
{
    if(!bearings.length)
    {
        return 0;
    }
    let sinSum = 0;
    let cosSum = 0;
    bearings.forEach(value => {
        const rad = value * Math.PI / 180;
        sinSum += Math.sin(rad);
        cosSum += Math.cos(rad);
    });
    let average = Math.atan2(sinSum, cosSum) * 180 / Math.PI;
    if(average < 0)
    {
        average += 360;
    }
    return average;
}

function calculateAverageSpeed(speeds)
{
    if(!speeds.length)
    {
        return 0;
    }
    return speeds.reduce((a, b) => a + b, 0) / speeds.length;
}

function pushDirectionSample(sd, direction)
{
    sd.directionHistory.push({time: Date.now(), value: direction});
    const cutoff = Date.now() - TEN_MINUTES * 1000;
    while(sd.directionHistory.length && sd.directionHistory[0].time < cutoff)
    {
        sd.directionHistory.shift();
    }
}

function pushSpeedSample(sd, speed)
{
    sd.speedHistory.push({time: Date.now(), value: speed});
    const cutoff = Date.now() - TEN_MINUTES * 1000;
    while(sd.speedHistory.length && sd.speedHistory[0].time < cutoff)
    {
        sd.speedHistory.shift();
    }
}

function peakSpeedSample(sd, windowSeconds)
{
    const now = Date.now();
    let peak = null;
    sd.speedHistory.forEach(sample => {
        if(now - sample.time <= windowSeconds * 1000 &&
            (!peak || sample.value > peak.value))
        {
            peak = sample;
        }
    });
    return peak;
}

function directionAtTime(sd, time)
{
    let nearest = null;
    sd.directionHistory.forEach(sample => {
        if(!nearest ||
            Math.abs(sample.time - time) < Math.abs(nearest.time - time))
        {
            nearest = sample;
        }
    });
    return nearest && Math.abs(nearest.time - time) <= 5000
        ? nearest.value
        : null;
}

/*
==================================================
CHART BUFFERS
==================================================
*/

function pushDirectionChartSample(sd, direction)
{
    if(sd.lastChartDirection !== null)
    {
        const delta = direction - sd.lastChartDirection;
        if(delta > 180)
        {
            sd.chartOffset -= 360;
        }
        else if(delta < -180)
        {
            sd.chartOffset += 360;
        }
    }
    sd.lastChartDirection = direction;

    sd.directionChartData.push({
        time: Date.now(),
        value: direction + sd.chartOffset
    });
    const cutoff = Date.now() - ONE_HOUR * 1000;
    while(sd.directionChartData.length > 0 &&
        sd.directionChartData[0].time < cutoff)
    {
        sd.directionChartData.shift();
    }
    sd.lastDirectionUpdate = Date.now();
}

function pushSpeedChartSample(sd, speed)
{
    sd.speedChartData.push({time: Date.now(), value: speed});
    const cutoff = Date.now() - ONE_HOUR * 1000;
    while(sd.speedChartData.length > 0 &&
        sd.speedChartData[0].time < cutoff)
    {
        sd.speedChartData.shift();
    }
    sd.lastSpeedUpdate = Date.now();
}

/*
==================================================
CHART DRAWING
==================================================
*/

function resizeChart(canvas)
{
    if(!canvas)
    {
        return false;
    }
    const container = canvas.parentElement;
    canvas.width = container.clientWidth;
    canvas.height = container.clientHeight;
    return true;
}

function chartLost(canvas)
{
    canvas?.classList.add("chart-lost");
}

function chartOK(canvas)
{
    canvas?.classList.remove("chart-lost");
}

function drawDataLostOverlay(ctx, width, height)
{
    ctx.fillStyle = "rgba(255,0,0,0.15)";
    ctx.fillRect(0, 0, width, height);

    ctx.fillStyle = "#ff6666";
    ctx.font = "bold 16px Arial";
    ctx.textAlign = "right";
    ctx.fillText("DATA LOST", width - 10, 20);
}

function updateChartLoss(canvas, ctx, geometry, lastUpdate, now)
{
    if(now - lastUpdate > 60000)
    {
        chartLost(canvas);
        drawDataLostOverlay(ctx, geometry.width, geometry.height);
    }
    else
    {
        chartOK(canvas);
    }
}

function drawChartWaitingForData(ctx, width, height, canvas)
{
    chartOK(canvas);
    ctx.fillStyle = cssVar("--chart-text");
    ctx.font = "bold 20px Arial";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("WAITING FOR DATA", width / 2, height / 2);
}

function chartGeometry(canvas)
{
    const width = canvas.width;
    const height = canvas.height;
    const leftMargin = 40;
    const rightMargin = 20;
    const topMargin = 15;
    const bottomMargin = 35;
    return {
        width,
        height,
        leftMargin,
        rightMargin,
        topMargin,
        bottomMargin,
        plotWidth: width - leftMargin - rightMargin,
        plotHeight: height - topMargin - bottomMargin
    };
}

function drawChartTimeGrid(ctx, geometry, now)
{
    ctx.textAlign = "center";
    for(let mins = 60; mins >= 0; mins -= 10)
    {
        const x =
            geometry.leftMargin +
            ((60 - mins) / 60) * geometry.plotWidth;

        ctx.strokeStyle = cssVar("--chart-grid");
        ctx.beginPath();
        ctx.moveTo(x, geometry.topMargin);
        ctx.lineTo(x, geometry.height - geometry.bottomMargin);
        ctx.stroke();

        const label = new Date(now - mins * 60000).toLocaleTimeString(
            [],
            {hour: "2-digit", minute: "2-digit"}
        );
        ctx.fillStyle = cssVar("--chart-text");
        ctx.fillText(label, x, geometry.height - 10);
    }
}

function drawSpeedChartFor(inst)
{
    const canvas = el(inst, "windSpeedChart");
    if(!canvas || !instanceVisible(inst))
    {
        return;
    }
    resizeChart(canvas);

    const ctx = canvas.getContext("2d");
    const geometry = chartGeometry(canvas);
    const stationId = instanceStationId(inst);
    const sd = stationId === null ? null : stationBuffers(stationId);
    const data = sd ? sd.speedChartData : [];

    ctx.clearRect(0, 0, geometry.width, geometry.height);
    ctx.fillStyle = cssVar("--chart-background");
    ctx.fillRect(0, 0, geometry.width, geometry.height);

    if(data.length < 2)
    {
        drawChartWaitingForData(ctx, geometry.width, geometry.height, canvas);
        return;
    }

    const values = data.map(point => WindSpeedUnits.convert(point.value));
    let minValue = Math.floor(Math.min(...values));
    let maxValue = Math.ceil(Math.max(...values));
    if(maxValue - minValue < 10)
    {
        maxValue = minValue + 10;
    }
    const range = maxValue - minValue;

    /*
    Horizontal grid
    */
    ctx.strokeStyle = cssVar("--chart-grid");
    ctx.lineWidth = 1;
    ctx.fillStyle = cssVar("--chart-text");
    ctx.font = "10px Arial";
    ctx.textAlign = "right";

    for(let i = 0; i <= 5; i++)
    {
        const y =
            geometry.topMargin +
            ((5 - i) / 5) * geometry.plotHeight;
        ctx.beginPath();
        ctx.moveTo(geometry.leftMargin, y);
        ctx.lineTo(geometry.width - geometry.rightMargin, y);
        ctx.stroke();

        const speed = minValue + (range / 5) * i;
        ctx.fillText(
            speed.toFixed(0) + " " + WindSpeedUnits.getLabel(),
            geometry.leftMargin - 8,
            y + 4
        );
    }

    /*
    Y axis
    */
    ctx.strokeStyle = cssVar("--chart-grid");
    ctx.beginPath();
    ctx.moveTo(geometry.leftMargin, geometry.topMargin);
    ctx.lineTo(geometry.leftMargin, geometry.height - geometry.bottomMargin);
    ctx.stroke();

    const now = Date.now();

    drawChartTimeGrid(ctx, geometry, now);

    /*
    Trend line
    */
    ctx.strokeStyle = cssVar("--chart-series-speed");
    ctx.lineWidth = 1;
    ctx.beginPath();

    data.forEach((point, index) => {
        const ageSeconds = (now - point.time) / 1000;
        const x =
            geometry.leftMargin +
            (1 - ageSeconds / ONE_HOUR) * geometry.plotWidth;
        const y =
            geometry.topMargin +
            (1 - (WindSpeedUnits.convert(point.value) - minValue) / range) *
            geometry.plotHeight;
        if(index === 0)
        {
            ctx.moveTo(x, y);
        }
        else
        {
            ctx.lineTo(x, y);
        }
    });

    ctx.stroke();

    /*
    Current value marker
    */
    const last = data[data.length - 1];
    const lastY =
        geometry.topMargin +
        (1 - (WindSpeedUnits.convert(last.value) - minValue) / range) *
        geometry.plotHeight;

    ctx.fillStyle = cssVar("--main-text");
    ctx.beginPath();
    ctx.arc(geometry.width - geometry.rightMargin, lastY, 4, 0, Math.PI * 2);
    ctx.fill();
    updateChartLoss(canvas, ctx, geometry, sd.lastSpeedUpdate, now);
}

function drawDirectionChartFor(inst)
{
    const canvas = el(inst, "windDirectionChart");
    if(!canvas || !instanceVisible(inst))
    {
        return;
    }
    resizeChart(canvas);

    const ctx = canvas.getContext("2d");
    const geometry = chartGeometry(canvas);
    const stationId = instanceStationId(inst);
    const sd = stationId === null ? null : stationBuffers(stationId);
    const data = sd ? sd.directionChartData : [];

    ctx.clearRect(0, 0, geometry.width, geometry.height);
    ctx.fillStyle = cssVar("--chart-background");
    ctx.fillRect(0, 0, geometry.width, geometry.height);

    if(data.length < 2)
    {
        drawChartWaitingForData(ctx, geometry.width, geometry.height, canvas);
        return;
    }

    const values = data.map(point => point.value);
    const minValue = Math.min(...values);
    const maxValue = Math.max(...values);
    const range = Math.max(20, maxValue - minValue);

    /*
    Horizontal grid
    */
    ctx.strokeStyle = cssVar("--chart-grid");
    ctx.lineWidth = 1;
    ctx.fillStyle = cssVar("--chart-text");
    ctx.font = "10px Arial";
    ctx.textAlign = "right";

    for(let i = 0; i <= 4; i++)
    {
        const y =
            geometry.topMargin +
            ((4 - i) / 4) * geometry.plotHeight;
        ctx.beginPath();
        ctx.moveTo(geometry.leftMargin, y);
        ctx.lineTo(geometry.width - geometry.rightMargin, y);
        ctx.stroke();

        const value = minValue + (range / 4) * i;
        const displayBearing = ((value % 360) + 360) % 360;
        ctx.fillText(
            displayBearing.toFixed(0) + "°",
            geometry.leftMargin - 8,
            y + 4
        );
    }

    /*
    Y axis
    */
    ctx.strokeStyle = cssVar("--chart-grid");
    ctx.beginPath();
    ctx.moveTo(geometry.leftMargin, geometry.topMargin);
    ctx.lineTo(geometry.leftMargin, geometry.height - geometry.bottomMargin);
    ctx.stroke();

    const now = Date.now();

    drawChartTimeGrid(ctx, geometry, now);

    /*
    Trend line
    */
    ctx.strokeStyle = cssVar("--chart-series-direction");
    ctx.lineWidth = 1;
    ctx.beginPath();

    data.forEach((point, index) => {
        const ageSeconds = (now - point.time) / 1000;
        const x =
            geometry.leftMargin +
            (1 - ageSeconds / ONE_HOUR) * geometry.plotWidth;
        const y =
            geometry.topMargin +
            (1 - (point.value - minValue) / range) * geometry.plotHeight;
        if(index === 0)
        {
            ctx.moveTo(x, y);
        }
        else
        {
            ctx.lineTo(x, y);
        }
    });

    ctx.stroke();

    /*
    Current marker
    */
    const last = data[data.length - 1];
    const lastY =
        geometry.topMargin +
        (1 - (last.value - minValue) / range) * geometry.plotHeight;

    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.arc(geometry.width - geometry.rightMargin, lastY, 4, 0, Math.PI * 2);
    ctx.fill();

    updateChartLoss(canvas, ctx, geometry, sd.lastDirectionUpdate, now);
}

function drawChartsForStation(stationId)
{
    widgetInstances.forEach(inst => {
        if(instanceStationId(inst) !== stationId)
        {
            return;
        }
        if(inst.type === "wind-speed-trend")
        {
            drawSpeedChartFor(inst);
        }
        else if(inst.type === "wind-direction-trend")
        {
            drawDirectionChartFor(inst);
        }
    });
}

/*
==================================================
DIALS
==================================================
*/

function updateDirectionDial(inst, direction)
{
    let delta = direction - (inst.state.displayedDirection % 360);
    if(delta > 180)
    {
        delta -= 360;
    }
    else if(delta < -180)
    {
        delta += 360;
    }
    inst.state.displayedDirection += delta;

    const needle = el(inst, "windNeedle");
    if(needle)
    {
        needle.style.transform = `rotate(${inst.state.displayedDirection}deg)`;
    }
    const value = el(inst, "directionValue");
    if(value)
    {
        value.innerHTML = Math.round(direction) + "°";
    }
}

function updateSpeedDial(inst, speed)
{
    const angle =
        WIND_DIAL_START +
        (speed / MAX_WIND_SPEED) * WIND_DIAL_SWEEP;

    const needle = el(inst, "speedNeedle");
    if(needle)
    {
        needle.style.transform = `rotate(${angle}deg)`;
    }
    const value = el(inst, "speedValue");
    if(value)
    {
        value.innerHTML = WindSpeedUnits.format(speed);
    }
}

/*
==================================================
ALERTS
==================================================
*/

function computeActiveAlerts(reading, capabilities)
{
    const alertConfig = [
        {sensor: "windSpeed", label: "Wind Speed", unit: "kts"},
        {sensor: "electricField", label: "Electric Field", unit: "kV/m"},
        {sensor: "humidity", label: "Humidity", unit: "%"},
        {sensor: "pressure", label: "Pressure", unit: "hPa", inverse: true},
        {sensor: "temperature", label: "Temperature", unit: "°C"}
    ];
    const thresholds = getAlertThresholds();
    const alerts = [];

    alertConfig.forEach(config => {
        if(!capabilities.has(config.sensor)) return;
        const value = Number(reading?.[config.sensor]);
        if(!Number.isFinite(value)) return;

        const level = evaluateAlertLevel(config.sensor, value);
        if(level === "NORMAL") return;

        const threshold = config.inverse
            ? (level === "DANGEROUS" ? thresholds.pressureDanger : thresholds.pressureWarning)
            : thresholds[config.sensor + (level === "DANGEROUS" ? "Danger" : "Warning")];

        alerts.push({
            sensorId: config.sensor,
            sensor: config.label,
            level,
            value,
            unit: config.unit,
            threshold
        });
    });

    return alerts;
}

function persistAlertTransitions(stationId, alerts, timestamp)
{
    if(dashboardAccessRole !== "admin")
    {
        return;
    }

    fetch("/api/alerts", {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": dashboardCsrfToken
        },
        body: JSON.stringify({
            stationId,
            timestamp,
            alerts: alerts.map(alert => ({
                sensor: alert.sensorId,
                severity: alert.level,
                value: alert.value,
                threshold: alert.threshold
            }))
        })
    }).catch(error => {
        console.warn("Alert transition save failed", error);
    });
}

function renderAlertRows(container, alerts, feedTimestamp)
{
    if(!container) return;

    container.replaceChildren();
    if(!alerts.length)
    {
        const empty = document.createElement("div");
        empty.className = "alert-empty";
        empty.append(
            createStatusIcon("ok"),
            document.createTextNode(`No active alerts as of ${formatAlertTimestamp(feedTimestamp)}`)
        );
        container.appendChild(empty);
        return;
    }

    alerts.forEach(alert => {
        const row = document.createElement("div");
        const severityClass =
            alert.level === "DANGEROUS" ? "danger" : "warning";
        row.className = "alert-row alert-" + severityClass;

        const valueText = alert.sensorId === "windSpeed"
            ? WindSpeedUnits.format(alert.value)
            : alert.sensorId === "temperature"
            ? TemperatureUnits.format(alert.value)
            : `${alert.value.toFixed(1)}${alert.unit}`;
        const thresholdText = alert.sensorId === "windSpeed"
            ? WindSpeedUnits.format(alert.threshold)
            : alert.sensorId === "temperature"
            ? TemperatureUnits.format(alert.threshold)
            : alert.threshold;

        const body = document.createElement("div");
        body.className = "alert-body";
        const title = document.createElement("strong");
        title.textContent = `${alert.sensor} · ${alert.level}`;
        const detail = document.createElement("span");
        detail.className = "alert-detail";
        detail.textContent = `${valueText} (threshold ${thresholdText})`;
        body.append(title, detail);

        const time = document.createElement("span");
        time.className = "alert-time";
        time.textContent = formatAlertTimestamp(feedTimestamp);

        row.append(createStatusIcon(severityClass), body, time);
        container.appendChild(row);
    });
}

/*
==================================================
WIDGET UPDATES
==================================================
*/

function updateWindDirectionWidget(inst)
{
    const station = instanceStation(inst);
    const stationId = instanceStationId(inst);
    if(!station || stationId === null)
    {
        return;
    }
    const sd = stationBuffers(stationId);
    const capabilities = new Set(station.capabilities || []);
    const direction = Number(sd.latest?.reading?.windDirection);
    const valueEl = el(inst, "directionValue");

    if(capabilities.has("windDirection") &&
        Number.isFinite(direction) &&
        !sd.latest?.feedLost)
    {
        sensorOKEl(valueEl);
        updateDirectionDial(inst, direction);
    }
    else if(capabilities.has("windDirection"))
    {
        sensorLostEl(valueEl);
    }

    const now = Date.now();
    const oneMin = sd.directionHistory
        .filter(x => now - x.time <= ONE_MINUTE * 1000)
        .map(x => x.value);
    const tenMin = sd.directionHistory.map(x => x.value);

    const avg1 = el(inst, "avg1min");
    if(avg1)
    {
        avg1.innerHTML = calculateAverageBearing(oneMin).toFixed(0) + "°";
    }
    const avg10 = el(inst, "avg10min");
    if(avg10)
    {
        avg10.innerHTML = calculateAverageBearing(tenMin).toFixed(0) + "°";
    }

    [
        {window: ONE_MINUTE, name: "gustDirection1min"},
        {window: TEN_MINUTES, name: "gustDirection10min"}
    ].forEach(item => {
        const element = el(inst, item.name);
        if(!element)
        {
            return;
        }
        const peak = peakSpeedSample(sd, item.window);
        const gustDirection = peak ? directionAtTime(sd, peak.time) : null;
        element.textContent =
            gustDirection === null ? "N/A" : gustDirection.toFixed(0) + "°";
    });
}

function updateWindSpeedWidget(inst)
{
    const station = instanceStation(inst);
    const stationId = instanceStationId(inst);
    if(!station || stationId === null)
    {
        return;
    }
    const sd = stationBuffers(stationId);
    const capabilities = new Set(station.capabilities || []);
    const speed = Number(sd.latest?.reading?.windSpeed);
    const valueEl = el(inst, "speedValue");

    if(capabilities.has("windSpeed") &&
        Number.isFinite(speed) &&
        !sd.latest?.feedLost)
    {
        sensorOKEl(valueEl);
        updateSpeedDial(inst, speed);
    }
    else if(capabilities.has("windSpeed"))
    {
        sensorLostEl(valueEl);
    }

    const now = Date.now();
    const oneMin = sd.speedHistory
        .filter(x => now - x.time <= ONE_MINUTE * 1000)
        .map(x => x.value);
    const tenMin = sd.speedHistory.map(x => x.value);

    const avg1 = el(inst, "avgSpeed1min");
    if(avg1)
    {
        avg1.innerHTML = WindSpeedUnits.format(calculateAverageSpeed(oneMin));
    }
    const avg10 = el(inst, "avgSpeed10min");
    if(avg10)
    {
        avg10.innerHTML = WindSpeedUnits.format(calculateAverageSpeed(tenMin));
    }

    [
        {window: ONE_MINUTE, name: "gustSpeed1min"},
        {window: TEN_MINUTES, name: "gustSpeed10min"}
    ].forEach(item => {
        const element = el(inst, item.name);
        if(!element)
        {
            return;
        }
        const peak = peakSpeedSample(sd, item.window);
        element.textContent =
            peak ? WindSpeedUnits.format(peak.value) : "N/A";
    });
}

function updateEnvironmentalWidget(inst)
{
    const station = instanceStation(inst);
    const stationId = instanceStationId(inst);
    if(!station || stationId === null)
    {
        return;
    }
    const sd = stationBuffers(stationId);
    const reading = sd.latest?.reading;
    const capabilities = new Set(station.capabilities || []);
    const feedLost = Boolean(sd.latest?.feedLost);

    const scalarReadings = [
        {sensor: "electricField", name: "field", unit: "kV/m", digits: 1},
        {sensor: "temperature", name: "temp", unit: "°C", digits: 1},
        {sensor: "humidity", name: "humidity", unit: "%", digits: 1},
        {sensor: "pressure", name: "pressure", unit: "hPa", digits: 1}
    ];

    scalarReadings.forEach(item => {
        if(!capabilities.has(item.sensor)) return;
        const element = el(inst, item.name);
        if(!element) return;
        const value = reading?.[item.sensor] === null ||
            reading?.[item.sensor] === undefined
            ? Number.NaN
            : Number(reading[item.sensor]);

        if(Number.isFinite(value) && !feedLost)
        {
            sensorOKEl(element);
            element.textContent = item.sensor === "temperature"
                ? TemperatureUnits.format(value, item.digits)
                : `${value.toFixed(item.digits)} ${item.unit}`;
        }
        else
        {
            sensorLostEl(element);
        }
    });
}

function updateActiveAlertsWidget(inst)
{
    const stationId = instanceStationId(inst);
    if(stationId === null)
    {
        renderAlertRows(el(inst, "alerts"), [], null);
        return;
    }
    const sd = stationBuffers(stationId);
    renderAlertRows(
        el(inst, "alerts"),
        sd.activeAlerts?.alerts || [],
        sd.activeAlerts?.timestamp || null
    );
}

/*
==================================================
SENSOR EVENTS WIDGET
==================================================
*/

async function loadSensorEventsFor(inst)
{
    const container = el(inst, "sensorEvents");
    if(!container)
    {
        return;
    }
    const stationId = instanceStationId(inst);
    if(stationId === null)
    {
        container.textContent = "Location unavailable";
        return;
    }

    try
    {
        const eventQuery = new URLSearchParams({
            stationId: stationId,
            limit: "50",
            order: "desc",
            t: String(Date.now())
        });

        const response = await fetch(
            "/api/events?" + eventQuery.toString(),
            {cache: "no-store"}
        );

        if(!response.ok)
        {
            throw new Error(`Event request failed: ${response.status}`);
        }

        const payload = await response.json();
        const events = Array.isArray(payload.events) ? payload.events : [];

        container.innerHTML = "";

        const appendEmpty = () => {
            const empty = document.createElement("div");
            empty.className = "alert-empty";
            empty.append(
                createStatusIcon("ok"),
                document.createTextNode("No recent sensor events")
            );
            container.replaceChildren(empty);
        };

        const recentEvents = events
            .filter(event => {
                const age = Date.now() - new Date(event.timestamp).getTime();
                return Number.isFinite(age) && age >= 0 && age < 30000;
            })
            .slice(0, 5);

        if(!recentEvents.length)
        {
            appendEmpty();
            return;
        }

        recentEvents.forEach(event => {
            const sensor = String(event.sensor_id || "Unknown");
            const typeKey = String(event.event_type || "EVENT").toUpperCase();
            const type = typeKey.replaceAll("_", " ");

            const severityClass =
                event.severity === "DANGEROUS" ||
                ["SENSOR_LOSS", "STATION_OFFLINE", "ALERT_ESCALATED"].includes(typeKey)
                    ? "alert-danger"
                    : ["SENSOR_RESTORED", "STATION_ONLINE", "ALERT_CLEARED"].includes(typeKey)
                        ? "alert-ok"
                        : "alert-warning";

            const iconKind =
                severityClass === "alert-danger"
                    ? "danger"
                    : severityClass === "alert-ok"
                        ? "ok"
                        : "warning";

            const row = document.createElement("div");
            row.className = "sensor-event-row " + severityClass;

            const timeText = new Date(event.timestamp).toLocaleTimeString(
                [],
                {hour: "2-digit", minute: "2-digit", second: "2-digit"}
            );

            const sensorLabel = document.createElement("strong");
            sensorLabel.textContent =
                sensor === "station"
                    ? String(event.station_id || "Station")
                    : sensor;

            const typeLabel = document.createElement("span");
            typeLabel.className = "alert-detail";
            typeLabel.textContent = type;

            const body = document.createElement("div");
            body.className = "alert-body";
            body.append(sensorLabel, typeLabel);

            const timeLabel = document.createElement("span");
            timeLabel.className = "alert-time";
            timeLabel.textContent = timeText;

            row.append(createStatusIcon(iconKind), body, timeLabel);
            container.appendChild(row);

            const remainingTime =
                30000 - (Date.now() - new Date(event.timestamp).getTime());

            setTimeout(() => {
                row.remove();
                if(!container.querySelector(".sensor-event-row"))
                {
                    appendEmpty();
                }
            }, Math.max(0, remainingTime));
        });
    }
    catch(error)
    {
        console.error("Sensor event load failed", error);
        container.innerHTML = "Sensor data unavailable";
    }
}

function refreshSensorEvents()
{
    instancesOfType("sensor-events").forEach(loadSensorEventsFor);
}

/*
==================================================
STATION OVERVIEW AND HEALTH WIDGETS
==================================================
*/

function renderStationOverviewInto(container)
{
    if(!container)
    {
        return;
    }
    container.replaceChildren();
    if(!dashboardStations.length)
    {
        container.textContent = "No locations available.";
        return;
    }
    dashboardStations.forEach(station => {
        const statusClass = String(station.status || "OFFLINE").toLowerCase();
        const tile = document.createElement("div");
        tile.className = `overview-tile health-${statusClass}`;
        const kind = statusClass === "online"
            ? "ok"
            : statusClass === "warning" ? "warning" : "danger";
        const failed = Object.values(station.sensors || {})
            .filter(s => s.status === "FAILED").length;
        const alerts = (station.activeAlerts || []).length;
        const title = document.createElement("strong");
        title.append(createStatusIcon(kind), document.createTextNode(` ${station.name}`));
        const detail = document.createElement("span");
        const parts = [station.status];
        if(alerts) parts.push(`${alerts} alert${alerts === 1 ? "" : "s"}`);
        if(failed) parts.push(`${failed} sensor${failed === 1 ? "" : "s"} lost`);
        detail.textContent = parts.join(" · ");
        tile.append(title, detail);
        container.appendChild(tile);
    });
}

function renderStationHealthInto(container)
{
    if(!container)
    {
        return;
    }
    container.replaceChildren();

    if(!dashboardStations.length)
    {
        container.textContent = "No stations have reported data yet.";
        return;
    }

    dashboardStations.forEach(station => {
        const row = document.createElement("section");
        const statusClass = String(station.status || "OFFLINE").toLowerCase();
        row.className = `station-health-row health-${statusClass}`;

        const heading = document.createElement("div");
        heading.className = "station-health-heading";

        const name = document.createElement("strong");
        name.textContent = `${station.name} (${station.stationId})`;

        const state = document.createElement("span");
        state.className = "station-health-state";
        const stateKind = statusClass === "online"
            ? "ok"
            : statusClass === "warning" ? "warning" : "danger";
        state.append(
            createStatusIcon(stateKind),
            document.createTextNode(station.ageSeconds === null ||
                station.ageSeconds === undefined
                ? station.status
                : `${station.status} · ${Math.max(0, Math.floor(station.ageSeconds))}s`)
        );

        heading.append(name, state);
        row.appendChild(heading);

        const sensors = document.createElement("ul");
        sensors.className = "sensor-health-list";
        Object.entries(station.sensors || {}).forEach(([sensorId, sensor]) => {
            const item = document.createElement("li");
            const sensorStatus = String(sensor.status).toLowerCase();
            item.className = `sensor-health-item sensor-${sensorStatus}`;
            item.append(
                createStatusIcon(
                    sensorStatus === "ok"
                        ? "ok"
                        : sensorStatus === "failed" ? "danger" : "warning"
                ),
                document.createTextNode(` ${sensorId}: ${sensor.status}`)
            );
            sensors.appendChild(item);
        });

        if(sensors.childElementCount)
        {
            row.appendChild(sensors);
        }

        container.appendChild(row);
    });
}

function refreshStationWidgets()
{
    instancesOfType("station-overview").forEach(inst => {
        renderStationOverviewInto(el(inst, "stationOverview"));
    });
    instancesOfType("station-health").forEach(inst => {
        renderStationHealthInto(el(inst, "stationHealth"));
    });
}

/*
==================================================
STATUS STRIP
==================================================
The strip summarises every location shown by the
active layout: worst system status, worst electric
field level and the newest reading timestamp.
*/

function updateSystemStatusText(label)
{
    const statusText = document.getElementById("systemStatusText");
    if(statusText)
    {
        statusText.textContent = label;
    }
}

function setSystemStatus(status)
{
    const led = document.getElementById("systemStatusLed");
    if(!led)
    {
        return;
    }
    if(status === "OFFLINE")
    {
        led.className = "status-led led-red";
        updateSystemStatusText("OFFLINE");
    }
    else if(status === "WARNING")
    {
        led.className = "status-led led-yellow";
        updateSystemStatusText("DEGRADED");
    }
    else
    {
        led.className = "status-led led-green";
        updateSystemStatusText("ONLINE");
    }
}

function stationLiveStatus(station)
{
    const sd = stationBuffers(station.stationId);
    if(station.dataSource === "simulator")
    {
        return sd.latest?.status || "OFFLINE";
    }
    return station.status || "OFFLINE";
}

function updateFieldStatusCell(boundStations)
{
    const cell = document.querySelector('[data-strip-sensor="electricField"]');
    const status = document.getElementById("fieldStatus");
    if(!cell || !status)
    {
        return;
    }

    const fieldStations = boundStations.filter(
        station => (station.capabilities || []).includes("electricField")
    );
    cell.hidden = !fieldStations.length;
    if(!fieldStations.length)
    {
        return;
    }

    let worst = 0;
    let anyValue = false;
    fieldStations.forEach(station => {
        const sd = stationBuffers(station.stationId);
        const field = Number(sd.latest?.reading?.electricField);
        if(!Number.isFinite(field) || sd.latest?.feedLost)
        {
            return;
        }
        anyValue = true;
        worst = Math.max(worst, Math.abs(field));
    });

    if(!anyValue)
    {
        status.className = "offline";
        status.textContent = "DATA LOST";
    }
    else if(worst >= 15)
    {
        status.className = "danger";
        status.textContent = "LIGHTNING";
    }
    else if(worst >= 8)
    {
        status.className = "watch";
        status.textContent = "WATCH";
    }
    else
    {
        status.className = "normal";
        status.textContent = "NORMAL";
    }
}

function updateStatusStrip()
{
    const boundStations = boundStationIds()
        .map(findStation)
        .filter(Boolean);

    if(!boundStations.length)
    {
        setSystemStatus("OFFLINE");
        updateFieldStatusCell([]);
        return;
    }

    const statuses = boundStations.map(stationLiveStatus);
    if(statuses.includes("OFFLINE"))
    {
        setSystemStatus("OFFLINE");
    }
    else if(statuses.includes("WARNING"))
    {
        setSystemStatus("WARNING");
    }
    else
    {
        setSystemStatus("ONLINE");
    }

    updateFieldStatusCell(boundStations);

    let newest = null;
    boundStations.forEach(station => {
        const sd = stationBuffers(station.stationId);
        const timestamp = sd.latest?.timestamp;
        const time = timestamp ? new Date(timestamp).getTime() : Number.NaN;
        if(Number.isFinite(time) && (newest === null || time > newest.time))
        {
            newest = {time, timestamp};
        }
    });

    const timestampEl = document.getElementById("timestamp");
    if(timestampEl)
    {
        timestampEl.textContent = newest
            ? "UTC: " + newest.timestamp
            : "No readings received";
    }
}

function updateNoLocationsNotice()
{
    const notice = document.getElementById("noLocationsNotice");
    const message = document.getElementById("noLocationsMessage");
    const dashboard = document.querySelector("main.dashboard");
    if(!notice || !message || !dashboard)
    {
        return;
    }

    const empty = dashboardStations.length === 0;
    notice.hidden = !empty;
    dashboard.hidden = empty;
    if(!empty)
    {
        return;
    }

    message.replaceChildren();
    if(dashboardAccessRole === "admin")
    {
        const link = document.createElement("a");
        link.href = "settings.html";
        link.textContent = "Settings page";
        message.append(
            "There are no enabled locations. Open the ",
            link,
            " to add a new location."
        );
    }
    else
    {
        message.textContent =
            "There are no locations available. Ask an administrator to add a location in Settings.";
    }
}

/*
==================================================
DATA FLOW
==================================================
*/

async function loadDashboardStations()
{
    try
    {
        const response =
            await fetch("/api/stations?t=" + Date.now(), {cache: "no-store"});

        if(response.status === 401 ||
            (response.redirected && new URL(response.url).pathname === "/login.html"))
        {
            window.location.replace("/login.html");
            return;
        }

        if(!response.ok)
        {
            throw new Error(`Station request failed: ${response.status}`);
        }

        const payload = await response.json();
        dashboardAccessRole = payload.access || "admin";
        dashboardCsrfToken = payload.csrfToken || "";
        dashboardStations = (payload.stations || []).filter(
            station => station.enabled !== false
        );

        updateNoLocationsNotice();
        widgetInstances.forEach(updateStationBinding);
        refreshStationWidgets();
        refreshStationPickers();
    }
    catch(error)
    {
        console.error("Station list load failed", error);
    }
}

function readingFromSimulatorXml(xml)
{
    const sensorSelectors = {
        windDirection: ["wind direction", "windDirection", "direction", "wind > direction"],
        windSpeed: ["wind speed", "windSpeed", "speed", "wind > speed"],
        electricField: ["electricField", "field", "electric-field"],
        temperature: ["temperature", "temp"],
        humidity: ["humidity", "relativeHumidity"],
        pressure: ["pressure", "barometer"]
    };
    const reading = {};
    Object.entries(sensorSelectors).forEach(([sensor, selectors]) => {
        reading[sensor] = sensorValueMissing(xml, selectors)
            ? null
            : Number(getXmlText(xml, selectors, "0"));
    });
    reading.timestamp = getXmlText(
        xml,
        ["timestamp", "time"],
        new Date().toISOString()
    );
    return reading;
}

async function updateSimulatorStation(station, sd)
{
    const response = await fetch(
        "simulator_data/" +
        encodeURIComponent(station.stationId) +
        ".xml?t=" + Date.now(),
        {cache: "no-store"}
    );

    if(response.status === 401 ||
        (response.redirected && new URL(response.url).pathname === "/login.html"))
    {
        window.location.replace("/login.html");
        return;
    }

    if(!response.ok)
    {
        throw new Error(`Simulator feed request failed: ${response.status}`);
    }

    const xmlText = await response.text();
    const xml = parseXmlSafely(
        xmlText,
        "simulator_data/" + station.stationId + ".xml"
    );
    if(!xml)
    {
        return;
    }

    const reading = readingFromSimulatorXml(xml);
    const age = (Date.now() - new Date(reading.timestamp).getTime()) / 1000;
    const feedLost =
        !Number.isFinite(age) ||
        age > 30 ||
        getXmlText(xml, "status", "ONLINE").toUpperCase() !== "ONLINE";
    const status = (!Number.isFinite(age) || age > 30)
        ? "OFFLINE"
        : age > 10 ? "WARNING" : "ONLINE";

    sd.latest = {
        reading,
        timestamp: reading.timestamp,
        status,
        feedLost
    };

    if(Number.isFinite(reading.windDirection) && reading.windDirection !== null)
    {
        pushDirectionSample(sd, reading.windDirection);
        pushDirectionChartSample(sd, reading.windDirection);
    }
    if(Number.isFinite(reading.windSpeed) && reading.windSpeed !== null)
    {
        pushSpeedSample(sd, reading.windSpeed);
        pushSpeedChartSample(sd, reading.windSpeed);
    }
}

function updateLiveStation(station, sd)
{
    const reading = station.current;
    const timestamp = reading?.timestamp || station.lastSeen || null;
    const capabilities = new Set(station.capabilities || []);

    sd.latest = {
        reading: reading || null,
        timestamp,
        status: station.status || "OFFLINE",
        feedLost: !reading || station.status === "OFFLINE"
    };

    if(reading && timestamp !== sd.lastReadingTimestamp)
    {
        const direction = Number(reading.windDirection);
        const speed = Number(reading.windSpeed);
        if(capabilities.has("windDirection") && Number.isFinite(direction))
        {
            pushDirectionSample(sd, direction);
            pushDirectionChartSample(sd, direction);
        }
        if(capabilities.has("windSpeed") && Number.isFinite(speed))
        {
            pushSpeedSample(sd, speed);
            pushSpeedChartSample(sd, speed);
        }
        sd.lastReadingTimestamp = timestamp;
    }
}

async function updateStationData(stationId)
{
    const station = findStation(stationId);
    if(!station)
    {
        return;
    }
    const sd = stationBuffers(stationId);

    try
    {
        if(station.dataSource === "simulator")
        {
            await updateSimulatorStation(station, sd);
        }
        else
        {
            updateLiveStation(station, sd);
        }
    }
    catch(error)
    {
        console.error(error);
        return;
    }

    const alerts = computeActiveAlerts(
        sd.latest?.reading,
        new Set(station.capabilities || [])
    );
    const timestamp = sd.latest?.timestamp || new Date().toISOString();
    sd.activeAlerts = {alerts, timestamp};
    persistAlertTransitions(stationId, alerts, timestamp);
}

const WIDGET_UPDATERS = {
    "wind-direction": updateWindDirectionWidget,
    "wind-direction-trend": drawDirectionChartFor,
    "wind-speed": updateWindSpeedWidget,
    "wind-speed-trend": drawSpeedChartFor,
    "environmental": updateEnvironmentalWidget,
    "active-alerts": updateActiveAlertsWidget
};

function updateWidgets()
{
    widgetInstances.forEach(inst => {
        WIDGET_UPDATERS[inst.type]?.(inst);
    });
}

async function updateWeather()
{
    try
    {
        await Promise.all(boundStationIds().map(updateStationData));
        updateWidgets();
        updateStatusStrip();
        refreshReadingBadges();
    }
    catch(error)
    {
        console.error(error);
    }
}

/*
==================================================
ONE-HOUR HISTORY SEEDING
==================================================
*/

async function loadHistory(stationId)
{
    const sd = stationBuffers(stationId);
    try
    {
        const endTime = Date.now();
        const cutoff = endTime - ONE_HOUR * 1000;

        const query = new URLSearchParams({
            stationId,
            start: new Date(cutoff).toISOString(),
            end: new Date(endTime).toISOString(),
            limit: "5000"
        });

        const response = await fetch(
            "/api/history?" + query.toString(),
            {cache: "no-store"}
        );

        if(!response.ok)
        {
            throw new Error(`History request failed: ${response.status}`);
        }

        const payload = await response.json();
        const readings = Array.isArray(payload.readings)
            ? payload.readings
            : [];

        sd.directionChartData.length = 0;
        sd.speedChartData.length = 0;
        sd.lastChartDirection = null;
        sd.chartOffset = 0;

        readings.forEach(reading => {
            const readingTime = new Date(reading.timestamp).getTime();
            if(!Number.isFinite(readingTime))
            {
                return;
            }

            if(reading.windDirection !== null)
            {
                const direction = Number(reading.windDirection);
                if(!Number.isFinite(direction))
                {
                    return;
                }
                if(sd.lastChartDirection !== null)
                {
                    const delta = direction - sd.lastChartDirection;
                    if(delta > 180)
                    {
                        sd.chartOffset -= 360;
                    }
                    else if(delta < -180)
                    {
                        sd.chartOffset += 360;
                    }
                }
                sd.lastChartDirection = direction;
                sd.directionChartData.push({
                    time: readingTime,
                    value: direction + sd.chartOffset
                });
            }

            if(reading.windSpeed !== null)
            {
                const speed = Number(reading.windSpeed);
                if(!Number.isFinite(speed))
                {
                    return;
                }
                sd.speedChartData.push({time: readingTime, value: speed});
            }
        });

        sd.lastDirectionUpdate = Date.now();
        sd.lastSpeedUpdate = Date.now();

        drawChartsForStation(stationId);
    }
    catch(error)
    {
        sd.historyLoaded = false;
        console.error("History load failed", error);
    }
}

function ensureHistoryLoaded(stationId)
{
    const sd = stationBuffers(stationId);
    if(sd.historyLoaded)
    {
        return;
    }
    sd.historyLoaded = true;
    loadHistory(stationId);
}

/*
==================================================
READING BADGES
==================================================
*/

const READING_BADGES = {
    lost: {icon: "danger", label: "No data"},
    danger: {icon: "danger", label: "Dangerous"},
    warning: {icon: "warning", label: "Warning"},
    ok: {icon: "ok", label: "Normal"}
};

function refreshReadingBadges()
{
    document.querySelectorAll(".sensor-reading[data-sensor]").forEach(tile =>
    {
        const valueEl = tile.querySelector(".small-value");
        if(!valueEl) return;

        const text = valueEl.textContent.trim();
        if(text.startsWith("--"))
        {
            tile.querySelector(".reading-badge")?.remove();
            tile.classList.remove("reading-lost", "reading-danger", "reading-warning", "reading-ok");
            return;
        }
        let state = "lost";
        const number = Number.parseFloat(text);
        if(!valueEl.classList.contains("sensor-lost") && Number.isFinite(number))
        {
            const sensor = tile.dataset.sensor;
            const value = sensor === "temperature" && text.includes("\u00b0F")
                ? TemperatureUnits.toCelsius(number)
                : number;
            const level = evaluateAlertLevel(sensor, value);
            state = level === "DANGEROUS"
                ? "danger"
                : level === "WARNING"
                    ? "warning"
                    : "ok";
        }

        let badge = tile.querySelector(".reading-badge");
        if(!badge)
        {
            badge = document.createElement("span");
            badge.className = "reading-badge";
            tile.querySelector("h3")?.after(badge);
        }
        if(badge.dataset.state === state) return;

        badge.dataset.state = state;
        const info = READING_BADGES[state];
        badge.title = info.label;
        badge.setAttribute("role", "img");
        badge.setAttribute("aria-label", info.label);
        badge.replaceChildren(createStatusIcon(info.icon));
        tile.classList.remove("reading-lost", "reading-danger", "reading-warning", "reading-ok");
        tile.classList.add(`reading-${state}`);
    });
}

/*
==================================================
DASHBOARD LAYOUTS
==================================================
A layout is a list of widget instances, each bound to a
location, so one dashboard can mix sensors from several
locations. Admins manage shared layouts; the dropdown in
the status strip switches between the layouts a user can see.
*/

const dashboardLayout = {
    editing: false,
    csrf: "",
    dragged: null,
    layouts: {},
    active: "Default",
    selected: "Default",
    assigned: [],
    isAdmin: false,
    snapshot: null
};

function defaultWidgets()
{
    return Object.keys(WIDGET_TYPES).map(type => ({
        id: type,
        type,
        station: ""
    }));
}

function normalizeLayout(layout)
{
    const widgets = (Array.isArray(layout?.widgets) ? layout.widgets : [])
        .filter(entry => entry && typeof entry === "object" && WIDGET_TYPES[entry.type])
        .map(entry => ({
            id: String(entry.id || entry.type),
            type: String(entry.type),
            station: String(entry.station || "")
        }));
    return {
        widgets: widgets.length ? widgets : defaultWidgets(),
        hidden: Array.isArray(layout?.hidden) ? layout.hidden.map(String) : []
    };
}

function dashboardWidgets()
{
    return Array.from(
        document.querySelectorAll("main.dashboard > [data-widget-id]")
    );
}

function instanceForRoot(root)
{
    return widgetInstances.find(inst => inst.root === root) || null;
}

function currentWidgetEntries()
{
    return dashboardWidgets()
        .map(instanceForRoot)
        .filter(Boolean)
        .map(inst => ({
            id: inst.id,
            type: inst.type,
            station: inst.stationId || ""
        }));
}

function currentHiddenWidgets()
{
    return dashboardWidgets()
        .filter(w => w.classList.contains("widget-layout-hidden"))
        .map(w => w.dataset.widgetId);
}

function setWidgetHidden(root, hidden)
{
    root.classList.toggle("widget-layout-hidden", hidden);
    const box = root.querySelector(".widget-hide-toggle input");
    if(box)
    {
        box.checked = !hidden;
    }
}

function captureSelectedLayout()
{
    dashboardLayout.layouts[dashboardLayout.selected] = {
        widgets: currentWidgetEntries(),
        hidden: currentHiddenWidgets()
    };
}

function uniqueInstanceId(type)
{
    let candidate = type;
    let counter = 2;
    const used = new Set(dashboardWidgets().map(w => w.dataset.widgetId));
    while(used.has(candidate))
    {
        candidate = `${type}-${counter}`;
        counter += 1;
    }
    return candidate;
}

function setLayoutMessage(text, isError)
{
    const message = document.getElementById("layoutMessage");
    if(message)
    {
        message.textContent = text || "";
        message.classList.toggle("layout-error", Boolean(isError));
    }
}

/*
==================================================
WIDGET INSTANCE CREATION AND STATION BINDING
==================================================
*/

function createWidgetInstance(entry)
{
    const template = document.querySelector(
        `template[data-widget-template="${entry.type}"]`
    );
    if(!template)
    {
        return null;
    }
    const root = template.content.firstElementChild.cloneNode(true);
    root.dataset.widgetId = entry.id;
    root.dataset.widgetType = entry.type;
    root.dataset.station = entry.station || "";

    const inst = {
        id: entry.id,
        type: entry.type,
        stationId: entry.station || "",
        root,
        state: {displayedDirection: 0}
    };

    if(entry.type === "wind-direction")
    {
        createCompassTicks(el(inst, "directionCompass"));
    }
    if(entry.type === "wind-speed")
    {
        createWindTicks(el(inst, "windGaugeSVG"));
        updateSpeedDial(inst, 0);
    }

    return inst;
}

function updateStationBinding(inst)
{
    const meta = WIDGET_TYPES[inst.type];
    if(!meta?.stationBound)
    {
        return;
    }

    const station = instanceStation(inst);
    const badge = el(inst, "stationBadge");
    if(badge)
    {
        badge.hidden = false;
        badge.textContent = station ? station.name : "Location unavailable";
        badge.classList.toggle("widget-station-missing", !station);
    }

    const picker = inst.root.querySelector(".widget-station-select select");
    const pickerValue = inst.stationId || defaultStationId();
    if(picker && picker.value !== pickerValue)
    {
        picker.value = pickerValue;
    }

    /*
    Hide sensors the bound location does not provide.
    While editing, everything stays visible so admins can
    rearrange widgets freely.
    */
    const capabilities = new Set(station?.capabilities || []);
    inst.root.querySelectorAll("[data-sensor]").forEach(element => {
        element.hidden =
            !dashboardLayout.editing && !capabilities.has(element.dataset.sensor);
    });
    if(inst.root.dataset.sensor !== undefined)
    {
        inst.root.hidden =
            !dashboardLayout.editing &&
            Boolean(station) &&
            !capabilities.has(inst.root.dataset.sensor);
    }
    if(inst.root.dataset.sensorGroup !== undefined)
    {
        inst.root.hidden =
            !dashboardLayout.editing &&
            Boolean(station) &&
            !inst.root.querySelector(".sensor-reading[data-sensor]:not([hidden])");
    }
}

function stationPickerOptions(select, selectedValue)
{
    select.replaceChildren();
    if(selectedValue && !findStation(selectedValue))
    {
        const missing = document.createElement("option");
        missing.value = selectedValue;
        missing.textContent = "Location unavailable";
        missing.disabled = true;
        select.appendChild(missing);
    }
    dashboardStations.forEach(station => {
        const option = document.createElement("option");
        option.value = station.stationId;
        option.textContent = station.name;
        select.appendChild(option);
    });
    if(!select.options.length)
    {
        const empty = document.createElement("option");
        empty.value = "";
        empty.textContent = "No locations available";
        empty.disabled = true;
        select.appendChild(empty);
    }
    select.value = selectedValue || defaultStationId();
}

function refreshStationPickers()
{
    document.querySelectorAll(".widget-station-select select").forEach(select => {
        const root = select.closest("[data-widget-id]");
        const inst = root ? instanceForRoot(root) : null;
        stationPickerOptions(select, inst ? inst.stationId || "" : "");
    });
    const addStation = document.querySelector("[data-add-station]");
    if(addStation)
    {
        stationPickerOptions(addStation, findStation(addStation.value) ? addStation.value : "");
    }
}

function removeWidgetInstance(inst)
{
    widgetInstances = widgetInstances.filter(other => other !== inst);
    inst.root.remove();
}

/*
==================================================
EDIT CHROME (admin only)
==================================================
*/

function decorateWidgetForEditing(inst)
{
    if(!dashboardLayout.isAdmin)
    {
        return;
    }
    const widget = inst.root;
    const editing = dashboardLayout.editing;

    /*
    All edit controls live in one bar at the top of the widget,
    so they never overlap the widget content.
    */
    const bar = document.createElement("div");
    bar.className = "widget-edit-bar";
    bar.hidden = !editing;

    const handle = document.createElement("button");
    handle.type = "button";
    handle.className = "widget-drag-handle";
    handle.textContent = "\u2807 Move";
    handle.setAttribute("aria-label", "Move widget. Use arrow keys to reorder.");
    handle.addEventListener("keydown", event => {
        if(["ArrowUp", "ArrowLeft"].includes(event.key))
        {
            event.preventDefault();
            moveWidget(widget, -1);
        }
        else if(["ArrowDown", "ArrowRight"].includes(event.key))
        {
            event.preventDefault();
            moveWidget(widget, 1);
        }
    });
    bar.appendChild(handle);

    if(WIDGET_TYPES[inst.type]?.stationBound)
    {
        const pickerLabel = document.createElement("label");
        pickerLabel.className = "widget-station-select";
        pickerLabel.title = "Location shown by this widget";
        const select = document.createElement("select");
        select.setAttribute(
            "aria-label",
            `Location for the ${WIDGET_TYPES[inst.type].label} widget`
        );
        stationPickerOptions(select, inst.stationId || "");
        select.addEventListener("change", () => {
            inst.stationId = select.value;
            widget.dataset.station = select.value;
            updateStationBinding(inst);
            const stationId = instanceStationId(inst);
            if(stationId !== null)
            {
                ensureHistoryLoaded(stationId);
            }
            updateWidgets();
            updateStatusStrip();
        });
        pickerLabel.append(select);
        bar.appendChild(pickerLabel);
    }

    const spacer = document.createElement("span");
    spacer.className = "widget-edit-spacer";
    bar.appendChild(spacer);

    const toggle = document.createElement("label");
    toggle.className = "widget-hide-toggle";
    toggle.innerHTML = '<input type="checkbox" checked> Show';
    toggle.querySelector("input").checked =
        !widget.classList.contains("widget-layout-hidden");
    toggle.querySelector("input").addEventListener("change", event => {
        setWidgetHidden(widget, !event.target.checked);
    });
    bar.appendChild(toggle);

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "widget-remove-btn";
    remove.textContent = "\u2715 Remove";
    remove.setAttribute("aria-label", "Remove this widget from the layout");
    remove.addEventListener("click", () => {
        removeWidgetInstance(inst);
        setLayoutMessage("Widget removed. Save to apply it.");
    });
    bar.appendChild(remove);

    widget.prepend(bar);

    widget.draggable = editing;

    widget.addEventListener("dragstart", event => {
        if(!dashboardLayout.editing)
        {
            return;
        }
        dashboardLayout.dragged = widget;
        widget.classList.add("widget-dragging");
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", widget.dataset.widgetId);
    });
    widget.addEventListener("dragend", () => {
        dashboardLayout.dragged = null;
        widget.classList.remove("widget-dragging");
        dashboardWidgets().forEach(w => w.classList.remove("widget-drop-target"));
    });
    widget.addEventListener("dragover", event => {
        const dragged = dashboardLayout.dragged;
        if(!dragged || dragged === widget)
        {
            return;
        }
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        dashboardWidgets().forEach(w =>
            w.classList.toggle("widget-drop-target", w === widget)
        );
    });
    widget.addEventListener("drop", event => {
        const dragged = dashboardLayout.dragged;
        if(!dragged || dragged === widget)
        {
            return;
        }
        event.preventDefault();
        const widgets = dashboardWidgets();
        if(widgets.indexOf(dragged) < widgets.indexOf(widget))
        {
            widget.after(dragged);
        }
        else
        {
            widget.before(dragged);
        }
    });
}

function moveWidget(widget, offset)
{
    const widgets = dashboardWidgets();
    const index = widgets.indexOf(widget);
    const target = widgets[index + offset];
    if(!target)
    {
        return;
    }
    if(offset < 0)
    {
        target.before(widget);
    }
    else
    {
        target.after(widget);
    }
    widget.querySelector(".widget-drag-handle")?.focus();
}

/*
==================================================
LAYOUT RENDERING AND SELECTION
==================================================
*/

function renderActiveLayout()
{
    const main = document.querySelector("main.dashboard");
    if(!main)
    {
        return;
    }
    const layout =
        dashboardLayout.layouts[dashboardLayout.selected] ||
        {widgets: defaultWidgets(), hidden: []};

    main.replaceChildren();
    widgetInstances = [];

    const hidden = new Set(layout.hidden || []);
    (layout.widgets || []).forEach(entry => {
        const inst = createWidgetInstance(entry);
        if(!inst)
        {
            return;
        }
        widgetInstances.push(inst);
        main.appendChild(inst.root);
        setWidgetHidden(inst.root, hidden.has(entry.id));
        decorateWidgetForEditing(inst);
        updateStationBinding(inst);
    });

    boundStationIds().forEach(ensureHistoryLoaded);
    refreshStationWidgets();
    refreshSensorEvents();
    updateWidgets();
    updateStatusStrip();
    refreshReadingBadges();
}

function visibleLayoutNames()
{
    return Object.keys(dashboardLayout.layouts);
}

function refreshLayoutSelect()
{
    const select = document.getElementById("dashboardLayoutSelect");
    if(!select)
    {
        return;
    }
    const names = visibleLayoutNames();
    select.replaceChildren(...names.map(name => {
        const option = document.createElement("option");
        option.value = name;
        option.textContent =
            name === dashboardLayout.active ? `${name} (default)` : name;
        option.selected = name === dashboardLayout.selected;
        return option;
    }));
    select.disabled = names.length < 2;
}

function selectLayout(name)
{
    if(!dashboardLayout.layouts[name])
    {
        return;
    }
    if(dashboardLayout.editing)
    {
        captureSelectedLayout();
    }
    dashboardLayout.selected = name;
    try
    {
        localStorage.setItem(LAYOUT_CHOICE_KEY, name);
    }
    catch
    {
        // Selection remains active for this page when storage is unavailable.
    }
    renderActiveLayout();
    refreshLayoutSelect();
}

function setKioskMode(enabled)
{
    document.body.classList.toggle("kiosk-mode", enabled);
    const url = new URL(window.location.href);
    if(enabled)
    {
        url.searchParams.set("kiosk", "1");
    }
    else
    {
        url.searchParams.delete("kiosk");
    }
    history.replaceState(null, "", url);
    if(enabled && document.documentElement.requestFullscreen && !document.fullscreenElement)
    {
        document.documentElement.requestFullscreen().catch(() => {});
    }
    if(!enabled && document.fullscreenElement)
    {
        document.exitFullscreen().catch(() => {});
    }
}

function setLayoutEditing(enabled)
{
    dashboardLayout.editing = enabled;
    document.body.classList.toggle("layout-editing", enabled);
    const toolbar = document.getElementById("layoutToolbar");
    if(toolbar)
    {
        const editButton = toolbar.querySelector("[data-layout-edit]");
        if(editButton)
        {
            editButton.hidden = enabled;
        }
        toolbar.querySelectorAll("[data-layout-active]").forEach(element => {
            element.hidden = !enabled;
        });
    }
    widgetInstances.forEach(inst => {
        inst.root.draggable = enabled;
        inst.root.querySelectorAll(".widget-edit-bar").forEach(element => {
            element.hidden = !enabled;
        });
        updateStationBinding(inst);
    });
    refreshLayoutSelect();
    setLayoutMessage(
        enabled
            ? "Drag widgets to rearrange, pick a location per widget, untick to hide, or add and remove widgets."
            : ""
    );
}

async function saveWidgetLayout()
{
    captureSelectedLayout();
    WeatherNotification.clear();
    try
    {
        const response = await fetch("/api/dashboard-layout", {
            method: "PUT",
            headers: {
                "Content-Type": "application/json",
                "X-CSRF-Token": dashboardLayout.csrf
            },
            body: JSON.stringify({
                layouts: dashboardLayout.layouts,
                active: dashboardLayout.active
            })
        });
        if(!response.ok)
        {
            let detail = "";
            try { detail = (await response.json()).error || ""; } catch(e) {}
            throw new Error(`${response.status} ${detail}`.trim());
        }
        setLayoutEditing(false);
        WeatherNotification.show("Layouts saved for all users.");
    }
    catch(error)
    {
        console.error("Layout save failed", error);
        setLayoutMessage(`Could not save the layout (${error.message}).`, true);
    }
}

/*
==================================================
LAYOUT TOOLBAR
==================================================
*/

function setupLayoutEditor()
{
    const main = document.querySelector("main.dashboard");
    if(!main)
    {
        return;
    }
    const toolbar = document.createElement("div");
    toolbar.id = "layoutToolbar";
    toolbar.className = "layout-toolbar";
    toolbar.innerHTML =
        '<div class="layout-toolbar-row">' +
        '<span class="layout-edit-group" data-layout-active hidden>' +
        '<span class="layout-group-label">Add widget</span>' +
        '<select data-add-type aria-label="Widget to add" title="Widget to add"></select>' +
        '<select data-add-station aria-label="Location for the new widget" title="Location for the new widget"></select>' +
        '<button type="button" class="layout-btn" data-layout-add title="Add this widget to the layout">\uFF0B Add</button>' +
        '</span>' +
        '<span class="layout-edit-group" data-layout-active hidden>' +
        '<span class="layout-group-label">Layouts</span>' +
        '<button type="button" class="layout-btn" data-layout-new title="Create a new layout from this one">\uFF0B New</button>' +
        '<button type="button" class="layout-btn" data-layout-default title="Show this layout to everyone by default">\u2605 Default</button>' +
        '<button type="button" class="layout-btn" data-layout-delete title="Delete this layout">\uD83D\uDDD1 Delete</button>' +
        '<button type="button" class="layout-btn" data-layout-reset title="Restore the original widgets">\u21BA Reset</button>' +
        '</span>'+
        '<span id="layoutMessage" class="layout-message" role="status"></span>' +
        '<span class="layout-spacer" aria-hidden="true"></span>' +
        '<button type="button" class="layout-btn" data-layout-cancel data-layout-active hidden>Cancel</button>' +
        '<button type="button" class="layout-btn layout-btn-primary" data-layout-save data-layout-active hidden>\u2714 Save</button>' +
        (dashboardLayout.isAdmin ? '<button type="button" class="layout-btn" data-layout-edit title="Rearrange, add and manage widgets and their locations">\u270E Edit layout</button>' : '') +
        '<button type="button" class="layout-btn" data-layout-kiosk title="Full-screen wall display (Esc to exit)">\u26F6 Kiosk</button>' +
        '</div>';
    main.before(toolbar);

    const typeSelect = toolbar.querySelector("[data-add-type]");
    Object.entries(WIDGET_TYPES).forEach(([type, meta]) => {
        const option = document.createElement("option");
        option.value = type;
        option.textContent = meta.label;
        typeSelect.appendChild(option);
    });
    stationPickerOptions(toolbar.querySelector("[data-add-station]"), "");

    const exit = document.createElement("button");
    exit.type = "button";
    exit.id = "kioskExit";
    exit.textContent = "Exit kiosk";
    exit.addEventListener("click", () => setKioskMode(false));
    document.body.appendChild(exit);
    document.addEventListener("keydown", event => {
        if(event.key === "Escape" && document.body.classList.contains("kiosk-mode"))
        {
            setKioskMode(false);
        }
    });

    toolbar.querySelector("[data-layout-kiosk]").addEventListener("click", () => {
        setKioskMode(true);
    });

    if(!dashboardLayout.isAdmin)
    {
        return;
    }

    toolbar.addEventListener("click", event => {
        const button = event.target.closest("button");
        if(!button)
        {
            return;
        }
        if(button.hasAttribute("data-layout-edit"))
        {
            dashboardLayout.snapshot = JSON.parse(JSON.stringify({
                layouts: dashboardLayout.layouts,
                active: dashboardLayout.active,
                selected: dashboardLayout.selected
            }));
            setLayoutEditing(true);
        }
        else if(button.hasAttribute("data-layout-save"))
        {
            saveWidgetLayout();
        }
        else if(button.hasAttribute("data-layout-cancel"))
        {
            Object.assign(dashboardLayout, dashboardLayout.snapshot);
            setLayoutEditing(false);
            renderActiveLayout();
            refreshLayoutSelect();
        }
        else if(button.hasAttribute("data-layout-reset"))
        {
            dashboardLayout.layouts[dashboardLayout.selected] = {
                widgets: defaultWidgets(),
                hidden: []
            };
            renderActiveLayout();
            setLayoutMessage("Default widgets restored. Save to apply it.");
        }
        else if(button.hasAttribute("data-layout-add"))
        {
            const type = toolbar.querySelector("[data-add-type]").value;
            const station = toolbar.querySelector("[data-add-station]").value;
            if(!WIDGET_TYPES[type])
            {
                return;
            }
            const inst = createWidgetInstance({
                id: uniqueInstanceId(type),
                type,
                station
            });
            if(!inst)
            {
                return;
            }
            widgetInstances.push(inst);
            document.querySelector("main.dashboard").appendChild(inst.root);
            decorateWidgetForEditing(inst);
            updateStationBinding(inst);
            const stationId = instanceStationId(inst);
            if(stationId !== null)
            {
                ensureHistoryLoaded(stationId);
            }
            refreshStationWidgets();
            if(inst.type === "sensor-events")
            {
                loadSensorEventsFor(inst);
            }
            updateWidgets();
            updateStatusStrip();
            setLayoutMessage(
                `Added ${WIDGET_TYPES[type].label}. Save to apply it.`
            );
        }
        else if(button.hasAttribute("data-layout-new"))
        {
            let name = "";
            try
            {
                name = (window.prompt("Name for the new layout (copies the current one):") || "").trim();
            }
            catch(error)
            {
                setLayoutMessage("This browser cannot name new layouts.", true);
                return;
            }
            if(!name)
            {
                return;
            }
            if(dashboardLayout.layouts[name] || Object.keys(dashboardLayout.layouts).length >= 10)
            {
                setLayoutMessage("That name is already used, or the 10 layout limit is reached.", true);
                return;
            }
            captureSelectedLayout();
            dashboardLayout.layouts[name] = JSON.parse(
                JSON.stringify(dashboardLayout.layouts[dashboardLayout.selected])
            );
            dashboardLayout.selected = name;
            refreshLayoutSelect();
            setLayoutMessage(`Editing the new "${name}" layout.`);
        }
        else if(button.hasAttribute("data-layout-default"))
        {
            dashboardLayout.active = dashboardLayout.selected;
            refreshLayoutSelect();
            setLayoutMessage(`"${dashboardLayout.selected}" will be the default for everyone once saved.`);
        }
        else if(button.hasAttribute("data-layout-delete"))
        {
            const names = Object.keys(dashboardLayout.layouts);
            if(names.length < 2)
            {
                setLayoutMessage("At least one layout is required.", true);
                return;
            }
            delete dashboardLayout.layouts[dashboardLayout.selected];
            const next = names.find(n => n !== dashboardLayout.selected);
            if(dashboardLayout.active === dashboardLayout.selected)
            {
                dashboardLayout.active = next;
            }
            dashboardLayout.selected = next;
            renderActiveLayout();
            refreshLayoutSelect();
        }
    });
}

/*
==================================================
HEALTH BANNER
==================================================
*/

async function loadHealthBanner()
{
    if(!dashboardLayout.isAdmin)
    {
        return;
    }
    try
    {
        const response = await fetch("/api/health", {cache: "no-store"});
        if(!response.ok)
        {
            return;
        }
        const warnings = (await response.json()).warnings || [];
        let banner = document.getElementById("healthBanner");
        if(!warnings.length)
        {
            banner?.remove();
            return;
        }
        if(!banner)
        {
            banner = document.createElement("a");
            banner.id = "healthBanner";
            banner.href = "health.html";
            document.querySelector(".status-strip")?.after(banner);
        }
        const danger = warnings.some(w => w.level === "danger");
        banner.className = `health-banner health-${danger ? "danger" : "warning"}`;
        banner.textContent = `${danger ? "⛔" : "⚠"} ${warnings.length} system warning${warnings.length === 1 ? "" : "s"}: ${warnings[0].area} – ${warnings[0].message}. View details`;
    }
    catch(error)
    {
        console.error("Health banner failed", error);
    }
}

/*
==================================================
STARTUP
==================================================
*/

async function loadLayoutState()
{
    try
    {
        const response = await fetch("/api/dashboard-layout", {cache: "no-store"});
        if(response.ok)
        {
            const state = await response.json();
            const layouts = {};
            Object.entries(state.layouts || {}).forEach(([name, layout]) => {
                layouts[name] = normalizeLayout(layout);
            });
            if(Object.keys(layouts).length)
            {
                dashboardLayout.layouts = layouts;
                dashboardLayout.active =
                    layouts[state.active] ? state.active : Object.keys(layouts)[0];
                dashboardLayout.assigned =
                    Array.isArray(state.assigned) ? state.assigned : [];
            }
        }
    }
    catch(error)
    {
        console.error("Dashboard layout load failed", error);
    }

    if(!Object.keys(dashboardLayout.layouts).length)
    {
        dashboardLayout.layouts = {
            Default: {widgets: defaultWidgets(), hidden: []}
        };
        dashboardLayout.active = "Default";
    }

    let choice = null;
    try
    {
        choice = localStorage.getItem(LAYOUT_CHOICE_KEY);
    }
    catch
    {
        choice = null;
    }
    const names = Object.keys(dashboardLayout.layouts);
    dashboardLayout.selected =
        (choice && dashboardLayout.layouts[choice] && choice) ||
        dashboardLayout.assigned.find(name => dashboardLayout.layouts[name]) ||
        (dashboardLayout.layouts[dashboardLayout.active]
            ? dashboardLayout.active
            : names[0]);
}

async function loadSessionInfo()
{
    try
    {
        const me = await fetch("/api/auth/me", {cache: "no-store"});
        if(me.ok)
        {
            const session = await me.json();
            dashboardLayout.isAdmin = session.role === "admin" && !session.readOnly;
            dashboardLayout.csrf = session.csrfToken || "";
        }
    }
    catch(error)
    {
        console.error("Session load failed", error);
    }
}

document.addEventListener(
    "DOMContentLoaded",
    async () =>
    {
        await WeatherPreferences.ready;

        await loadSessionInfo();
        await loadDashboardStations();
        await loadLayoutState();

        const select = document.getElementById("dashboardLayoutSelect");
        if(select)
        {
            select.addEventListener("change", () => {
                selectLayout(select.value);
            });
        }

        setupLayoutEditor();
        renderActiveLayout();
        refreshLayoutSelect();

        await updateWeather();

        loadHealthBanner();

        if(new URLSearchParams(window.location.search).has("kiosk"))
        {
            setKioskMode(true);
        }

        setInterval(updateWeather, 1000);
        setInterval(refreshSensorEvents, 30000);
        setInterval(loadDashboardStations, 5000);
        setInterval(loadHealthBanner, 60000);
    }
);

window.addEventListener("resize", () => {
    instancesOfType("wind-direction-trend").forEach(drawDirectionChartFor);
    instancesOfType("wind-speed-trend").forEach(drawSpeedChartFor);
});

window.addEventListener("weatherpreferenceschange", () =>
{
    instancesOfType("wind-speed").forEach(inst => {
        createWindTicks(el(inst, "windGaugeSVG"));
    });
    updateWidgets();
    updateStatusStrip();
    refreshReadingBadges();
});








