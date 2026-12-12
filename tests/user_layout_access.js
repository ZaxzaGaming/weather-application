(async () => {
    try {
        await loadAccounts();
        const rows = document.querySelectorAll(".account-row");
        function assert(condition, message) {
            if(!condition) throw new Error(message);
        }
        for(const row of [rows[0], rows[1]]) {
            const field = row.querySelector(".account-layout");
            assert(field.disabled, "Administrator layout controls must be disabled");
            assert(getComputedStyle(field).opacity === "0.55",
                "Administrator layout controls must be dimmed");
            assert([...field.querySelectorAll("input")].every(input => input.checked),
                "Administrators should show access to every layout");
            field.querySelector("input").click();
            assert(field.querySelector("input").checked,
                "Administrator layout controls must not change");
            assert(field.textContent.includes("Administrators can access all"),
                "Administrator layout access should be explained");
        }
        const viewerField = rows[2].querySelector(".account-layout");
        assert(!viewerField.disabled, "Viewer layout controls must remain editable");
        assert(!viewerField.querySelector('input[value="Default"]').checked,
            "Unassigned viewer layouts must stay unchecked");
        assert(viewerField.querySelector('input[value="Wall"]').checked,
            "Assigned viewer layouts must stay checked");
        viewerField.querySelector('input[value="Default"]').click();
        await new Promise(resolve => setTimeout(resolve, 0));
        const request = window.requests.find(item => item.url === "/api/dashboard-layout/assignment");
        assert(request && JSON.parse(request.body).username === "viewer",
            "Viewer assignment changes must still be saved");
        rows[2].querySelector("select").value = "admin";
        rows[2].querySelector("select").dispatchEvent(new Event("change"));
        assert(!viewerField.disabled, "Unsaved role changes must not change assignment controls");
        document.getElementById("result").textContent = "PASS: user layout access";
    } catch(error) {
        document.getElementById("result").textContent = `FAIL: ${error.message}`;
        throw error;
    }
})();
