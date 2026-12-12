function testLayoutStationPicker() {
    let assertions = 0;
    function equal(actual, expected) {
        if(JSON.stringify(actual) !== JSON.stringify(expected)) {
            throw new Error(`Expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
        }
        assertions++;
    }

    const select = document.createElement("select");
    dashboardStations = [
        {stationId: "1", name: "North", capabilities: []},
        {stationId: "2", name: "South", capabilities: []}
    ];
    stationPickerOptions(select, "");
    equal(Array.from(select.options, option => option.textContent), ["North", "South"]);
    equal(select.value, "1");
    stationPickerOptions(select, "2");
    equal(select.value, "2");

    stationPickerOptions(select, "removed");
    equal(select.value, "removed");
    equal(select.selectedOptions[0].textContent, "Location unavailable");
    equal(select.selectedOptions[0].disabled, true);

    const root = document.createElement("div");
    const label = document.createElement("label");
    label.className = "widget-station-select";
    label.appendChild(select);
    root.appendChild(label);
    const instance = {type: "wind-speed", stationId: "", root};
    stationPickerOptions(select, instance.stationId);
    dashboardStations.reverse();
    stationPickerOptions(select, instance.stationId);
    updateStationBinding(instance);
    equal(select.value, "2");
    equal(instance.stationId, "");

    const main = document.createElement("main");
    main.className = "dashboard";
    root.dataset.widgetId = "wind-speed";
    main.appendChild(root);
    document.body.appendChild(main);
    widgetInstances = [instance];
    const addSelect = document.createElement("select");
    addSelect.dataset.addStation = "";
    document.body.appendChild(addSelect);
    stationPickerOptions(addSelect, "1");
    dashboardStations = [dashboardStations[0]];
    refreshStationPickers();
    equal(addSelect.value, "2");
    equal(currentWidgetEntries()[0].station, "");
    instance.stationId = "1";
    refreshStationPickers();
    equal(select.value, "1");
    equal(select.selectedOptions[0].textContent, "Location unavailable");
    equal(currentWidgetEntries()[0].station, "1");

    dashboardStations = [];
    stationPickerOptions(select, "");
    equal(select.value, "");
    equal(select.selectedOptions[0].textContent, "No locations available");
    equal(select.selectedOptions[0].disabled, true);
    return {assertions};
}
