/* Smooth animations, responsive mobile drawer, scroll-reveal observer, and interactive helpers */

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
    // 1. Mobile navigation drawer toggle
    const navToggle = document.getElementById("nav-toggle");
    const navMenu = document.getElementById("nav-menu");
    if (navToggle && navMenu) {
        const closeMenu = () => {
            navMenu.classList.remove("is-open");
            navToggle.classList.remove("is-open");
            navToggle.setAttribute("aria-expanded", "false");
        };

        navToggle.addEventListener("click", () => {
            const willOpen = !navMenu.classList.contains("is-open");
            navMenu.classList.toggle("is-open", willOpen);
            navToggle.classList.toggle("is-open", willOpen);
            navToggle.setAttribute("aria-expanded", willOpen ? "true" : "false");
        });

        navMenu.querySelectorAll("a.nav-link").forEach((link) => {
            link.addEventListener("click", closeMenu);
        });

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") closeMenu();
        });

        window.addEventListener("resize", () => {
            if (window.innerWidth > 900) closeMenu();
        });
    }

    // 2. Adaptive floating navbar shadow on scroll
    const topbar = document.getElementById("topbar");
    if (topbar) {
        const updateNavbar = () => {
            if (window.scrollY > 12) {
                topbar.classList.add("scrolled");
            } else {
                topbar.classList.remove("scrolled");
            }
        };
        updateNavbar();
        window.addEventListener("scroll", updateNavbar, { passive: true });
    }

    // 3. Smooth scroll-reveal + animated progress bars & trend chart
    const revealTargets = document.querySelectorAll(".reveal");
    const activateElement = (el) => {
        el.classList.add("is-visible");
        el.querySelectorAll("[data-width]").forEach((bar) => {
            bar.style.width = bar.getAttribute("data-width") + "%";
        });
    };

    if ("IntersectionObserver" in window && revealTargets.length > 0) {
        const observer = new IntersectionObserver(
            (entries) => {
                entries.forEach((entry) => {
                    if (entry.isIntersecting) {
                        activateElement(entry.target);
                        observer.unobserve(entry.target);
                    }
                });
            },
            { threshold: 0.08, rootMargin: "0px 0px -20px 0px" }
        );
        revealTargets.forEach((el) => observer.observe(el));
    } else {
        revealTargets.forEach(activateElement);
    }

    // Also animate any progress bars outside .reveal blocks
    requestAnimationFrame(() => {
        document.querySelectorAll("[data-width]").forEach((bar) => {
            if (!bar.closest(".reveal")) {
                bar.style.width = bar.getAttribute("data-width") + "%";
            }
        });
    });

    // 4. Auto-dismiss non-error flash alerts
    document.querySelectorAll(".alert[data-auto-dismiss='true']").forEach((el) => {
        setTimeout(() => {
            el.style.display = "none";
        }, 5000);
    });
});
