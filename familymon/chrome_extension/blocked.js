const q = new URLSearchParams(location.search);
const host = q.get("host") || "This site";
const subject = q.get("subject") || "";
const until = q.get("until") || "";
const starts = q.get("starts") || ""; // set while the block runs ahead of the lesson
document.getElementById("title").textContent = `${host} isn't available right now`;
const noGames = q.get("reason") === "games";
let detail;
if (noGames) {
  detail = "Your parent switched games off for today";
} else if (starts) {
  detail = subject ? `${subject} starts at ${starts}` : `A lesson starts at ${starts}`;
} else {
  detail = subject ? `${subject} is in progress` : "A lesson is in progress";
}
if (until && !noGames) detail += ` (until ${until})`;
document.getElementById("detail").textContent = detail + ".";
document.getElementById("badge").textContent =
  noGames ? "No games today" : starts ? "Lesson starting" : "Lesson time";
if (noGames) document.getElementById("back").textContent = "This tab was moved here by familymon.";
// Keep these titles in step with LESSON_BLOCK_TITLE_RE in familymon/analyze/heuristics.py.
document.title = noGames ? `${host} — blocked, no games today` : `${host} — blocked during the lesson`;
