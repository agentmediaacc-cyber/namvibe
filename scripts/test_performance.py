"""NamVibe performance observation — measures timings for /."""
import time, pytest

BASE = "http://127.0.0.1:5000"

class TestPerformance:
    def test_timing_three_runs(self, pw):
        results = []
        b = pw.chromium.launch()
        for i in range(3):
            ctx = b.new_context(viewport={"width":1440,"height":1000})
            page = ctx.new_page()
            failed_requests = []
            page.on("requestfailed", lambda r: failed_requests.append(r.url))
            t0 = time.time()
            r = page.goto(BASE + "/", wait_until="networkidle")
            elapsed = time.time() - t0
            perf = page.evaluate("""() => {
                const nav = performance.getEntriesByType('navigation')[0];
                return {
                    domContentLoaded: nav ? Math.round(nav.domContentLoadedEventEnd) : 0,
                    loadEvent: nav ? Math.round(nav.loadEventEnd) : 0,
                };
            }""")
            results.append({
                "run": i+1, "status": r.status if r else 0,
                "elapsed_s": round(elapsed, 2),
                "domContentLoaded_ms": perf.get("domContentLoaded", 0),
                "loadEvent_ms": perf.get("loadEvent", 0),
                "failed_requests": failed_requests,
            })
            ctx.close()
        b.close()
        print("\n\n=== PERFORMANCE RESULTS ===")
        for r in results:
            print(f"Run {r['run']}: {r['status']} | {r['elapsed_s']}s total | DOMContentLoaded: {r['domContentLoaded_ms']}ms | Load: {r['loadEvent_ms']}ms | Failed: {r['failed_requests']}")
        for r in results:
            assert r["status"] == 200
            assert not r["failed_requests"], f"Failed requests: {r['failed_requests']}"
