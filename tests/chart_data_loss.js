function testChartDataLoss() {
    let assertions = 0;
    function equal(actual, expected) {
        if(actual !== expected) {
            throw new Error(`Expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
        }
        assertions++;
    }

    dashboardStations = [{stationId: "1"}];
    const now = Date.now();
    const state = stationBuffers("1");
    const points = [{time: now - 1000, value: 10}, {time: now, value: 20}];
    state.speedChartData = points;
    state.directionChartData = points;

    for(const [type, name, draw, update] of [
        ["wind-speed-trend", "windSpeedChart", drawSpeedChartFor, "lastSpeedUpdate"],
        ["wind-direction-trend", "windDirectionChart", drawDirectionChartFor, "lastDirectionUpdate"]
    ]) {
        const root = document.createElement("section");
        root.innerHTML = `<div style="width:400px;height:200px"><canvas data-el="${name}"></canvas></div>`;
        document.body.appendChild(root);
        const canvas = root.querySelector("canvas");
        const ctx = canvas.getContext("2d");
        const originalFillText = ctx.fillText;
        let labels = [];
        ctx.fillText = function(text, ...args) {
            labels.push(text);
            return originalFillText.call(this, text, ...args);
        };
        const inst = {type, stationId: "1", root};

        state[update] = now - 61000;
        draw(inst);
        equal(canvas.classList.contains("chart-lost"), true);
        equal(labels.includes("DATA LOST"), true);

        labels = [];
        state[update] = Date.now();
        draw(inst);
        equal(canvas.classList.contains("chart-lost"), false);
        equal(labels.includes("DATA LOST"), false);

        state[update] = now - 61000;
        if(type === "wind-speed-trend") state.speedChartData = [];
        else state.directionChartData = [];
        labels = [];
        canvas.classList.add("chart-lost");
        draw(inst);
        equal(canvas.classList.contains("chart-lost"), false);
        equal(labels.includes("WAITING FOR DATA"), true);
        equal(labels.includes("DATA LOST"), false);
        root.remove();
    }
    return {assertions};
}
