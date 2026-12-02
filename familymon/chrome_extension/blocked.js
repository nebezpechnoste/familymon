const q = new URLSearchParams(location.search);
const host = q.get("host") || "This site";
const subject = q.get("subject") || "";
const until = q.get("until") || "";
const starts = q.get("starts") || ""; // set while the block runs ahead of the lesson
document.getElementById("title").textContent = `${host} isn't available right now`;
let detail;
if (starts) {
  detail = subject ? `${subject} starts at ${starts}` : `A lesson starts at ${starts}`;
} else {
  detail = subject ? `${subject} is in progress` : "A lesson is in progress";
}
if (until) detail += ` (until ${until})`;
document.getElementById("detail").textContent = detail + ".";
document.getElementById("badge").textContent = starts ? "Lesson starting" : "Lesson time";
// Keep this title in step with LESSON_BLOCK_TITLE_RE in familymon/analyze/heuristics.py.
document.title = `${host} — blocked during the lesson`;
