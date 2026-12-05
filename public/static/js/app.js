/* Client-side progressive enhancement for Cloud Attendance Tracker */

function markAllStatus(targetStatus) {
    const radios = document.querySelectorAll('input[type="radio"][value="' + targetStatus + '"]');
    radios.forEach((radio) => {
        radio.checked = true;
    });
}

async function runHealthProbe() {
    const out = document.getElementById("health-probe-output");
    if (!out) return;
    out.textContent = "Probing /health and /api/status ...";
    try {
        const [healthRes, statusRes] = await Promise.all([
            fetch("/health?format=json"),
            fetch("/api/status"),
        ]);
        const healthJson = await healthRes.json();
        const statusJson = await statusRes.json();
        out.textContent = JSON.stringify(
            {
                health_http_status: healthRes.status,
                health_payload: healthJson,
                system_status: statusJson,
            },
            null,
            2
        );
    } catch (err) {
        out.textContent = "Probe failed: " + err;
    }
}

document.addEventListener("DOMContentLoaded", () => {
    // Auto-dismiss non-error flash alerts after 5 seconds
    document.querySelectorAll(".alert[data-auto-dismiss='true']").forEach((el) => {
        setTimeout(() => {
            el.style.display = "none";
        }, 5000);
    });
});
