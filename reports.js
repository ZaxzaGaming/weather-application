const reportForm = document.getElementById("reportForm");
const reportStation = document.getElementById("reportStation");
const reportStart = document.getElementById("reportStart");
const reportEnd = document.getElementById("reportEnd");
const reportStatus = document.getElementById("reportStatus");
const reportSummary = document.getElementById("reportSummary");
const reportMetrics = document.getElementById("reportMetrics");
const reportEvents = document.getElementById("reportEvents");
const reportEventLimit = document.getElementById("reportEventLimit");
const exportButton = document.getElementById("exportReport");
let selectedReport = null;
let reportStations = [];

const reportSensors = [
    {id: "windSpeed", label: "Wind Speed", unit: "kts", digits: 1},
    {id: "windDirection", label: "Wind Direction", unit: "°", digits: 1, circular: true},
    {id: "electricField", label: "Electric Field", unit: "kV/m", digits: 1},
    {id: "temperature", label: "Temperature", unit: "°C", digits: 1},
    {id: "humidity", label: "Humidity", unit: "%", digits: 1},
    {id: "pressure", label: "Pressure", unit: "hPa", digits: 1}
];

function localDateTimeValue(timestamp)
{
    const date = new Date(timestamp);
    const localDate = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return localDate.toISOString().slice(0, 16);
}

function toIso(value)
{
    const timestamp = new Date(value).getTime();
    return Number.isFinite(timestamp) ? new Date(timestamp).toISOString() : null;
}

function setCellText(cell, value)
{
    cell.textContent = value;
}

function createCell(value)
{
    const cell = document.createElement("td");
    setCellText(cell, value);
    return cell;
}

function formatMetric(value, metric)
{
    return value === null || value === undefined
        ? "--"
        : metric.id === "temperature"
        ? TemperatureUnits.format(Number(value), metric.digits)
        : `${Number(value).toFixed(metric.digits)} ${metric.unit}`;
}

function exportMetric(value, metric)
{
    if(value === null || value === undefined) return "";
    return metric.id === "temperature"
        ? TemperatureUnits.convert(Number(value)).toFixed(metric.digits)
        : value;
}

function formatEventValue(value, event)
{
    if(value === null || value === undefined) return "--";
    return event.sensor_id === "temperature"
        ? TemperatureUnits.format(Number(value))
        : Number(value).toFixed(1);
}

function makeSummaryItem(label, value)
{
    const item = document.createElement("div");
    item.className = "report-summary-item";
    const caption = document.createElement("span");
    caption.textContent = label;
    const metric = document.createElement("strong");
    metric.textContent = String(value);
    item.append(caption, metric);
    return item;
}

function renderSummary(report)
{
    reportSummary.replaceChildren(
        makeSummaryItem("Readings", report.sampleCount.toLocaleString()),
        makeSummaryItem("Alert transitions", report.events.alertTransitions.toLocaleString()),
        makeSummaryItem("Sensor transitions", report.events.sensorTransitions.toLocaleString()),
        makeSummaryItem("Station transitions", report.events.stationTransitions.toLocaleString())
    );

    document.getElementById("reportHeading").textContent =
        `${report.stationName} · ${new Date(report.start).toLocaleString()} to ${new Date(report.end).toLocaleString()}`;
}

function renderMetrics(report, station)
{
    reportMetrics.replaceChildren();
    const capabilities = new Set(station.capabilities || []);

    reportSensors.forEach(metric => {
        if(!capabilities.has(metric.id)) return;
        const stats = report.sensors[metric.id];
        const row = document.createElement("tr");
        const mean = metric.circular
            ? stats.circularMean
            : stats.average;
        row.append(
            createCell(metric.label),
            createCell(stats.count.toLocaleString()),
            createCell(stats.missing.toLocaleString()),
            createCell(formatMetric(stats.minimum, metric)),
            createCell(formatMetric(mean, metric)),
            createCell(formatMetric(stats.maximum, metric))
        );
        reportMetrics.appendChild(row);
    });
}

function gustRows(report)
{
    const gusts = report.windGusts;
    if(!gusts) return [];

    const definitions = [
        ["Peak gust", gusts.peakGust, true],
        ["Highest 1 min average", gusts.highestAverage1, false],
        ["Highest 10 min average", gusts.highestAverage10, false]
    ];

    return definitions.filter(([, value]) => value).map(([label, value, hasDirection]) => [
        label,
        `${Number(value.speed).toFixed(1)} kts`,
        hasDirection && value.direction !== null && value.direction !== undefined
            ? `${Math.round(value.direction)}°`
            : "--",
        new Date(value.timestamp).toLocaleString()
    ]);
}

function renderGusts(report, station)
{
    const section = document.getElementById("reportGustSection");
    const body = document.getElementById("reportGusts");
    const rows = (station.capabilities || []).includes("windSpeed") ? gustRows(report) : [];

    body.replaceChildren();
    section.hidden = !rows.length;
    rows.forEach(values => {
        const row = document.createElement("tr");
        row.append(...values.map(createCell));
        body.appendChild(row);
    });
}

function renderEvents(events, totalCount)
{
    reportEvents.replaceChildren();
    const displayLimit = 1000;

    if(!events.length)
    {
        const row = document.createElement("tr");
        const cell = createCell("No recorded events in this range.");
        cell.colSpan = 6;
        row.appendChild(cell);
        reportEvents.appendChild(row);
        reportEventLimit.textContent = "";
        return;
    }

    events.forEach(event => {
        const row = document.createElement("tr");
        row.append(
            createCell(new Date(event.timestamp).toLocaleString()),
            createCell(event.event_type.replaceAll("_", " ")),
            createCell(event.sensor_id),
            createCell(event.severity || "--"),
            createCell(formatEventValue(event.value, event)),
            createCell(formatEventValue(event.threshold, event))
        );
        reportEvents.appendChild(row);
    });

    reportEventLimit.textContent = totalCount > displayLimit
        ? `Showing the latest ${displayLimit.toLocaleString()} of ${totalCount.toLocaleString()} events.`
        : `${totalCount.toLocaleString()} events in this report.`;
}

function reportQueryUrl(path, stationId, start, end, extra = {})
{
    const url = new URL(path, window.location.href);
    url.searchParams.set("stationId", stationId);
    url.searchParams.set("start", start);
    url.searchParams.set("end", end);
    Object.entries(extra).forEach(([key, value]) => url.searchParams.set(key, value));
    return url;
}

async function generateReport(event)
{
    event?.preventDefault();
    const stationId = reportStation.value;
    const start = toIso(reportStart.value);
    const end = toIso(reportEnd.value);

    if(!stationId || !start || !end || start > end)
    {
        reportStatus.textContent = "Choose a station and a valid time range.";
        return;
    }

    reportStatus.textContent = "Generating report...";
    exportButton.disabled = true;

    try
    {
        const reportUrl = reportQueryUrl("/api/reports", stationId, start, end);
        const eventsUrl = reportQueryUrl("/api/events", stationId, start, end, {
            limit: "1000",
            order: "desc"
        });
        const [reportResponse, eventsResponse] = await Promise.all([
            fetch(reportUrl, {cache: "no-store"}),
            fetch(eventsUrl, {cache: "no-store"})
        ]);

        if(!reportResponse.ok || !eventsResponse.ok)
        {
            throw new Error("Report request failed.");
        }

        const reportPayload = await reportResponse.json();
        const eventsPayload = await eventsResponse.json();
        const station = reportStations.find(item => item.stationId === stationId);
        selectedReport = {
            report: reportPayload.report,
            events: eventsPayload.events || [],
            sensors: station?.capabilities || []
        };

        renderSummary(selectedReport.report);
        renderMetrics(selectedReport.report, station || {capabilities: []});
        renderGusts(selectedReport.report, station || {capabilities: []});
        renderEvents(selectedReport.events, selectedReport.report.events.total);
        reportStatus.textContent = selectedReport.report.sampleCount
            ? "Report generated."
            : "No readings found in this range.";
        exportButton.disabled = false;
    }
    catch(error)
    {
        console.error("Report generation failed", error);
        selectedReport = null;
        reportStatus.textContent = "Report data is unavailable.";
        reportEventLimit.textContent = "";
    }
}

function exportCsv()
{
    if(!selectedReport)
    {
        return;
    }

    const {report, events, sensors} = selectedReport;
    const rows = [
        ["Weather report", report.stationName],
        ["Station ID", report.stationId],
        ["Start", report.start],
        ["End", report.end],
        ["Readings", report.sampleCount],
        [],
        ["Measurement", "Samples", "Missing", "Minimum", "Average", "Maximum", "Unit"]
    ];

    reportSensors.filter(metric => sensors.includes(metric.id)).forEach(metric => {
        const stats = report.sensors[metric.id];
        rows.push([
            metric.label,
            stats.count,
            stats.missing,
            exportMetric(stats.minimum, metric),
            exportMetric(metric.circular ? stats.circularMean : stats.average, metric),
            exportMetric(stats.maximum, metric),
            metric.id === "temperature" ? TemperatureUnits.getLabel() : metric.unit
        ]);
    });

    const gustCsv = sensors.includes("windSpeed") ? gustRows(report) : [];
    if(gustCsv.length)
    {
        rows.push([], ["Wind gust", "Speed", "Direction at peak", "Time"], ...gustCsv);
    }

    rows.push([], ["Event time", "Event", "Sensor", "Severity", "Value", "Threshold"]);
    events.forEach(event => rows.push([
        event.timestamp,
        event.event_type,
        event.sensor_id,
        event.severity ?? "",
        event.sensor_id === "temperature" && event.value !== null && event.value !== undefined
            ? formatEventValue(event.value, event) : event.value ?? "",
        event.sensor_id === "temperature" && event.threshold !== null && event.threshold !== undefined
            ? formatEventValue(event.threshold, event) : event.threshold ?? ""
    ]));

    const csv = rows.map(row => row.map(value => {
        const text = String(value ?? "");
        return `"${text.replaceAll('"', '""')}"`;
    }).join(",")).join("\r\n");
    const blob = new Blob(["\ufeff", csv], {type: "text/csv;charset=utf-8"});
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `weather-report-${report.stationId}-${report.start.slice(0, 10)}-to-${report.end.slice(0, 10)}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function setRange(days)
{
    const station = reportStation.selectedOptions[0];
    if(!station) return;

    const stationData = station.dataset;
    const end = stationData.lastSeen ? new Date(stationData.lastSeen) : new Date();
    const start = new Date(end.getTime() - Number(days) * 24 * 60 * 60 * 1000);
    reportEnd.value = localDateTimeValue(end.getTime());
    reportStart.value = localDateTimeValue(start.getTime());
    generateReport();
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

async function loadStations()
{
    try
    {
        const response = await fetch(`/api/stations?t=${Date.now()}`, {cache: "no-store"});
        if(!response.ok) throw new Error(`Station request failed: ${response.status}`);
        const payload = await response.json();
        reportStations = Array.isArray(payload.stations)
            ? payload.stations.filter(station => station.enabled !== false)
            : [];
        reportStations = applyLayoutStationFilter(
            reportStations,
            await layoutStationFilter(payload.access)
        );

        reportStation.replaceChildren();
        reportStations.forEach(station => {
            const option = document.createElement("option");
            option.value = station.stationId;
            option.textContent = station.name;
            option.dataset.firstSeen = station.firstSeen || "";
            option.dataset.lastSeen = station.lastSeen || "";
            reportStation.appendChild(option);
        });

        if(!reportStations.length)
        {
            reportStatus.textContent = "No stations have reported data yet.";
            return;
        }

        setRange(7);
    }
    catch(error)
    {
        console.error("Report station load failed", error);
        reportStatus.textContent = "Station data is unavailable.";
    }
}

reportForm.addEventListener("submit", generateReport);
reportStation.addEventListener("change", () => setRange(7));
reportForm.querySelectorAll("[data-range]").forEach(button => {
    button.addEventListener("click", () => setRange(button.dataset.range));
});
exportButton.addEventListener("click", exportCsv);
window.addEventListener("weatherpreferenceschange", () => {
    if(!selectedReport) return;
    renderMetrics(selectedReport.report, {capabilities: selectedReport.sensors});
    renderEvents(selectedReport.events, selectedReport.report.events.total);
});
WeatherPreferences.ready.then(loadStations);
