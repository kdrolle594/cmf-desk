// Run by tests/test_web_js.py. Pure formatting helpers of the News tab.
import { ago, fmtDuration, sourceName } from "../../web/news.js";

const fail = (m) => { console.error(m); process.exit(1); };
const eq = (got, want, what) => { if (got !== want) fail(`${what}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`); };

eq(fmtDuration(0), "0:00", "fmtDuration(0)");
eq(fmtDuration(42), "0:42", "fmtDuration(42)");
eq(fmtDuration(42.9), "0:42", "fmtDuration(42.9)");
eq(fmtDuration(62), "1:02", "fmtDuration(62)");
eq(fmtDuration(3723), "1:02:03", "fmtDuration(3723)");
eq(fmtDuration(null), "", "fmtDuration(null)");
eq(fmtDuration(NaN), "", "fmtDuration(NaN)");

const now = 1_800_000_000;
eq(ago(now - 20, now), "just now", "ago 20 s");
eq(ago(now - 5 * 60, now), "5 min ago", "ago 5 min");
eq(ago(now - 2 * 3600 - 59, now), "2 h ago", "ago 2 h");
eq(ago(now - 3 * 86400, now), "3 d ago", "ago 3 d");
eq(ago(now + 30, now), "just now", "ago in the future");

eq(sourceName("https://www.youtube.com/@ZNSBahamas"), "ZNSBahamas", "handle");
eq(sourceName("https://www.youtube.com/@ZNSBahamas/videos"), "ZNSBahamas", "handle with tab");
eq(sourceName("https://www.youtube.com/channel/UCabc"), "UCabc", "channel id");
eq(sourceName("https://feeds.npr.org/500005/podcast.xml"), "feeds.npr.org", "podcast host");
console.log("ok");
