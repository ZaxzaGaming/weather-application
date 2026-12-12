function formatBytes(bytes) {
    if (!Number.isFinite(bytes)) return "–";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let value = bytes;
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
        value /= 1024;
        unit += 1;
    }
    return `${value.toFixed(unit ? 1 : 0)} ${units[unit]}`;
}

function formatTime(value) {
    if (!value) return "Never";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function cell(row, text, className) {
    const td = row.insertCell();
    td.textContent = text;
    if (className) td.className = className;
    return td;
}

function renderWarnings(warnings) {
    const box = document.getElementById("healthWarnings");
    box.replaceChildren();
    if (!warnings.length) {
        box.textContent = "✔ No warnings. Everything looks healthy.";
        return;
    }
    warnings.forEach(warning => {
        const item = document.createElement("div");
        item.className = `health-item health-${warning.level}`;
        item.textContent = `${warning.level === "danger" ? "⛔" : "⚠"} ${warning.area}: ${warning.message}`;
        box.appendChild(item);
    });
}

function renderSensors(stations) {
    const body = document.getElementById("sensorHealthBody");
    body.replaceChildren();
    stations.forEach(station => {
        station.sensors.forEach(sensor => {
            const row = body.insertRow();
            cell(row, station.name);
            cell(row, sensor.sensor);
            const level = sensor.status === "OK" ? "ok" : sensor.status === "FAILED" ? "danger" : "warning";
            cell(row, sensor.status, `health-${level}`);
            cell(row, formatTime(sensor.lastReported));
            cell(row, String(sensor.dropouts24h));
            cell(row, String(sensor.dropouts7d));
        });
    });
    if (!body.rows.length) cell(body.insertRow(), "No sensors configured");
}

function renderStorage(health) {
    const box = document.getElementById("storageHealth");
    box.replaceChildren();
    Object.entries(health.disks).forEach(([name, disk]) => {
        const item = document.createElement("div");
        item.className = `health-item health-${disk.level}`;
        item.textContent = `${name} drive: ${formatBytes(disk.freeBytes)} free of ${formatBytes(disk.totalBytes)} (${disk.percentFree}%)`;
        box.appendChild(item);
    });
    const backups = health.backups;
    if (backups) {
        const item = document.createElement("div");
        item.textContent = `Database ${formatBytes(backups.databaseBytes)} · ${backups.dataBackupCount} data backup(s) · newest: ${formatTime(backups.newestDataBackup)} · automatic backups ${backups.autoBackup ? "on" : "off"}`;
        box.appendChild(item);
    }
}

function renderAudit(entries) {
    const body = document.getElementById("auditBody");
    body.replaceChildren();
    entries.forEach(entry => {
        const row = body.insertRow();
        cell(row, formatTime(entry.at));
        cell(row, entry.user);
        cell(row, entry.action);
        cell(row, entry.detail);
    });
    if (!entries.length) cell(body.insertRow(), "No changes recorded yet");
}

async function loadHealth() {
    try {
        const [healthResponse, auditResponse] = await Promise.all([
            fetch("/api/health", {cache: "no-store"}),
            fetch("/api/admin/audit", {cache: "no-store"}),
        ]);
        if (!healthResponse.ok) throw new Error(`Health request failed (${healthResponse.status})`);
        const health = await healthResponse.json();
        renderWarnings(health.warnings);
        renderSensors(health.stations);
        renderStorage(health);
        if (auditResponse.ok) renderAudit((await auditResponse.json()).entries);
    } catch (error) {
        document.getElementById("healthWarnings").textContent = error.message;
    }
}

loadHealth();
setInterval(loadHealth, 30000);
