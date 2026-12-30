const q = new URLSearchParams(location.search);
const host = q.get("host") || "This site";
const subject = q.get("subject") || "";
const until = q.get("until") || "";
const starts = q.get("starts") || ""; // set while the block runs ahead of the lesson
document.getElementById("title").textContent = `${host} isn't available right now`;
const reasons = (q.get("reason") || "").split(" ");
const isYouTube = /(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com|youtubekids\.com)$/.test(host);
const off = isYouTube && q.get("no_youtube") ? "YouTube"
  : reasons.includes("games") ? "games" : "";
const todo = !off && Boolean(q.get("todo"));
let detail;
if (off) {
  detail = `Your parent switched ${off} off for today`;
} else if (todo) {
  detail = "It opens when a parent has approved everything on your to-do list";
} else if (starts) {
  detail = subject ? `${subject} starts at ${starts}` : `A lesson starts at ${starts}`;
} else {
  detail = subject ? `${subject} is in progress` : "A lesson is in progress";
}
if (until && !off) detail += ` (until ${until})`;
document.getElementById("detail").textContent = detail + ".";
document.getElementById("badge").textContent =
  off ? `No ${off} today` : todo ? "To-do list" : starts ? "Lesson starting" : "Lesson time";
document.getElementById("list").hidden = !todo;
if (off || todo) document.getElementById("back").textContent = "This tab was moved here by familymon.";
// Keep these titles in step with LESSON_BLOCK_TITLE_RE in familymon/analyze/heuristics.py.
document.title = off ? `${host} — blocked, no ${off} today`
  : todo ? `${host} — blocked until the to-do list is approved`
  : `${host} — blocked during the lesson`;
