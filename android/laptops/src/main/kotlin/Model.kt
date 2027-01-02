package io.github.nebezpechnoste.familymon

import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.util.Locale
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNamingStrategy
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/** The version of docs/reference/dashboard-api.md this app understands. */
internal const val API_VERSION = 1

@OptIn(ExperimentalSerializationApi::class)
internal val json = Json {
    ignoreUnknownKeys = true
    coerceInputValues = true
    explicitNulls = false
    namingStrategy = JsonNamingStrategy.SnakeCase
}

/** A laptop the parent has paired. `pin` is the hex SHA-256 of its public key. */
@Serializable
internal data class Laptop(
    val id: String,
    val label: String,
    val address: String,
    val pin: String,
    val user: String,
    val password: String,
) {
    /** Without the password, which must not end up in a log or a crash report. */
    override fun toString() = "Laptop($id)"
}

// --- GET /api/state ----------------------------------------------------------

@Serializable
internal data class State(
    val api: Int = API_VERSION,
    /** The laptop's own clock, with its offset. */
    val now: String = "",
    val date: String = "",
    val routine: Routine? = null,
    val block: Block = Block(),
    val limits: Limits? = null,
    val extra: Extra = Extra(),
    /** Null when the laptop's familymon cannot switch games off yet. */
    val games: Games? = null,
    /** Null when the laptop's familymon cannot switch YouTube yet. */
    val youtube: YouTube? = null,
    /** Null when the laptop's familymon keeps no to-do list yet. */
    val todo: Todo? = null,
    val control: Control = Control(),
    val lastRequest: LastRequest? = null,
    val heartbeat: Heartbeat? = null,
    val captureProblems: Map<String, Int> = emptyMap(),
    val secondsPerCategory: Map<String, Double> = emptyMap(),
    val conflicts: List<Conflict> = emptyList(),
    val schoolBreak: String? = null,
    /** Empty too when the laptop's familymon does not ask about programs yet. */
    val programs: Programs = Programs(),
)

/** Programs that the laptop did not recognise and nobody has answered for. `more`: not listed. */
@Serializable
internal data class Programs(val open: List<Program> = emptyList(), val more: Int = 0)

/** `name` is null for one that was used in personal time only. */
@Serializable
internal data class Program(val name: String? = null)

@Serializable
internal data class Routine(
    val active: String,
    val label: String = "",
    val start: String = "",
    val end: String = "",
    val restOfDay: Boolean = false,
    val pending: Boolean = false,
    val then: Routine? = null,
)

@Serializable
internal data class Block(val up: Boolean = false, val subject: String? = null, val until: String? = null)

internal const val CLOSED_TODAY = "today"
internal const val TIME_USED_UP = "time"

@Serializable
internal data class Limits(
    val gamesLeftSeconds: Double? = null,
    val gamesLimitSeconds: Double? = null,
    val gamesLimited: Boolean = false,
    val timeLeftSeconds: Double? = null,
    val openNow: Boolean = true,
    val openUntil: String? = null,
    /**
     * Why it is closed, apart from a bedtime or a break by hand: [CLOSED_TODAY], [TIME_USED_UP]
     * or, until it opens by itself, "hours". An older familymon does not say.
     */
    val staysClosed: String? = null,
)

@Serializable
internal data class Extra(
    val gamesMinutesGiven: Int = 0,
    val gamesMinutesMax: Int = 120,
    val openUntil: String? = null,
)

/**
 * `off`: no games for the rest of the day. They close at `from`. `failing`: they did not, the
 * laptop could not take the game time away yet.
 */
@Serializable
internal data class Games(val off: Boolean = false, val from: String? = null, val failing: Boolean = false)

/**
 * `byHand`: [BLOCK] or [ALLOW] for the rest of the day, null when the rules decide. `failing`:
 * Chrome on the laptop has not followed it.
 */
@Serializable
internal data class YouTube(
    val byHand: String? = null,
    val blocked: Boolean = false,
    val failing: Boolean = false,
) {
    /** What the one button does: the opposite of what holds, and then the end of that. */
    val next: String
        get() = if (byHand != null) USUAL else if (blocked) ALLOW else BLOCK
}

internal const val CLAIMED = "claimed"
internal const val APPROVED = "approved"

/**
 * `holds`: the unfinished list is what keeps the laptop in school time right now. It follows a
 * press by a few seconds. `error`: why the list cannot be read; there are no tasks then.
 */
@Serializable
internal data class Todo(
    val holds: Boolean = false,
    val error: String? = null,
    val tasks: List<Task> = emptyList(),
    /** Can tasks from the study app be added? An older familymon does not say, and cannot. */
    val studyTasks: Boolean = false,
    /** Can this laptop add a task in the parent's words and take off any unfinished task? */
    val taskButtons: Boolean = false,
    val otherTasks: List<Task> = emptyList(),
)

/**
 * `state`: [CLAIMED], when the child says it is done, or [APPROVED]; anything else is open.
 * `counts`: today waits for it. An approved one does not count, nor one added too late for today.
 * `every`: the days it comes back on, in English; null for a task that comes once.
 * `study`: how far a task from the study app is; null for any other.
 */
@Serializable
internal data class Task(
    val id: String = "",
    val title: String = "",
    val state: String = "open",
    val counts: Boolean = true,
    val every: List<String>? = null,
    val study: Progress? = null,
    val removable: Boolean = false,
    /** The first day, only for a task that is not on today's list. */
    val start: String? = null,
) {
    /** Is it on the list of the day after `day` too, if nobody approves it? */
    fun staysAfter(day: String): Boolean =
        every == null || parseDate(day)?.plusDays(1)?.dayOfWeek?.name?.lowercase(Locale.ROOT) in every
}

/** Questions answered, and how many of them right. Null while there are no numbers yet. */
@Serializable
internal data class Progress(
    val closed: Int? = null,
    val total: Int? = null,
    val right: Int? = null,
    /** All are answered. */
    val finished: Boolean = false,
)

@Serializable
internal data class Control(
    val enabled: Boolean = false,
    val whyNot: String? = null,
    val breakMinutes: Int = 30,
    /** School time and free time open a closed laptop. An older familymon does not do that. */
    val opensLaptop: Boolean = false,
)

/** How the last press went, from whichever client it came: `id` says which one it was. */
@Serializable
internal data class LastRequest(val id: String? = null, val ok: Boolean = false, val error: String? = null)

@Serializable
internal data class Heartbeat(
    val status: String = "",
    val session: String? = null,
    val ageSeconds: Double? = null,
)

@Serializable
internal data class Conflict(
    val start: String = "",
    val end: String = "",
    val durationSeconds: Double = 0.0,
    val category: String = "",
    val subject: String? = null,
)

// --- GET /api/day ------------------------------------------------------------

@Serializable
internal data class Day(
    val date: String = "",
    val blocks: List<TimeBlock> = emptyList(),
    val secondsPerCategory: Map<String, Double> = emptyMap(),
    val schoolBreak: String? = null,
    val routines: List<ManualRoutine> = emptyList(),
)

@Serializable
internal data class ManualRoutine(val label: String = "", val start: String = "", val end: String = "")

@Serializable
internal data class TimeBlock(
    val start: String = "",
    val end: String = "",
    val durationSeconds: Double = 0.0,
    val category: String = "unknown",
    val also: List<String> = emptyList(),
    @SerialName("wm_class") val app: String? = null,
    val title: String? = null,
    val personalTime: Boolean = false,
    val conflictSubject: String? = null,
)

// --- GET /api/study ----------------------------------------------------------

internal const val READY = "ready"
internal const val FAULT = "fault"

/**
 * What the study app has to choose from. `state`: only a [READY] list can be added from; [FAULT],
 * "asking", "old" and "never" are the others. `at` goes back to the laptop as it came.
 * `missing`: how many themes the study app has that cannot be read; null when that is not known.
 * `onList`: the unfinished tasks from it, which can be removed.
 */
@Serializable
internal data class StudyList(
    val state: String = "",
    val at: String? = null,
    val fault: String? = null,
    val missing: Int? = null,
    val weeks: List<StudyWeek> = emptyList(),
    val onList: List<StudyTask> = emptyList(),
) {
    val picks get() = weeks.flatMap { w -> w.themes.mapNotNull { it.pick } + listOfNotNull(w.pick) }

    /** `ticked` after a tap on `pick`. A week holds its themes, so theirs go out for it. */
    fun tick(ticked: Set<String>, pick: String): Set<String> {
        if (pick in ticked) return ticked - pick
        val within = weeks.find { it.pick == pick }?.themes.orEmpty().mapNotNull { it.pick }
        val more = ticked - within.toSet() + pick
        return if (more.size > MOST_PICKS) ticked else more
    }
}

/** The laptop takes no more at once. */
internal const val MOST_PICKS = 10

/** `pick`: what to send to add it. Null when that cannot be done, and `whyNot` says why. */
@Serializable
internal data class StudyWeek(
    val title: String = "",
    val subject: String = "",
    val closed: Int = 0,
    val total: Int = 0,
    val right: Int = 0,
    val pick: String? = null,
    val whyNot: String? = null,
    val themes: List<StudyTheme> = emptyList(),
)

@Serializable
internal data class StudyTheme(
    val title: String = "",
    val closed: Int = 0,
    val total: Int = 0,
    val right: Int = 0,
    val pick: String? = null,
    val whyNot: String? = null,
)

@Serializable
internal data class StudyTask(
    val id: String = "",
    val title: String = "",
    val closed: Int? = null,
    val total: Int? = null,
    val right: Int? = null,
)

/**
 * What adding would do. `countsFrom`: the first day that waits for the tasks. `missing`: as in
 * [StudyList]. `blocked`: the lesson block closes the study app. `enforced`: false when the to-do
 * list is switched off on the laptop and holds nothing.
 */
@Serializable
internal data class Preview(
    val tasks: List<NewTask> = emptyList(),
    val countsFrom: String = "",
    val opens: Boolean = true,
    val minRight: Int = 0,
    val missing: Int? = null,
    val blocked: Boolean = false,
    val enforced: Boolean = true,
)

@Serializable
internal data class NewTask(
    val title: String = "",
    val themes: Int = 0,
    val total: Int = 0,
    val left: Int = 0,
    val right: Int = 0,
)

// --- the buttons -------------------------------------------------------------

/** The two previews describe what their respective add presses would do. */
@Serializable
internal data class Outcome(
    val outcome: String = "",
    val error: String? = null,
    val id: String? = null,
    val preview: Preview? = null,
    val taskPreview: TaskPreview? = null,
)

@Serializable
internal data class TaskPreview(
    val id: String,
    val title: String,
    val start: String,
    val holdsFrom: String,
    val firstCount: String?,
    val every: List<String>? = null,
    val enforced: Boolean,
)

@Serializable
internal data class Detail(val detail: String? = null)

/** One press, as the form the laptop takes. */
internal sealed interface Press {
    val path: String
    val fields: Map<String, String>

    /** `routine` is one of the contract's names; `until` null means its usual length. */
    data class Switch(val routine: String, val until: LocalTime? = null) : Press {
        override val path = "routine"
        override val fields = buildMap {
            put("routine", routine)
            until?.let { put("until", it.hhmm()) }
        }
    }

    data class Games(val minutes: Int) : Press {
        override val path = "extra"
        override val fields = mapOf("games" to "$minutes")
    }

    data class GamesToday(val on: Boolean) : Press {
        override val path = "games"
        override val fields = mapOf("games" to if (on) "on" else "off")
    }

    /** [BLOCK], [ALLOW] or [USUAL], for the rest of the day. */
    data class YouTubeToday(val to: String) : Press {
        override val path = "youtube"
        override val fields = mapOf("youtube" to to)
    }

    /**
     * Approves a task, or sends it back. `day` is the date of the list the parent was looking at:
     * the laptop refuses a press for another one.
     */
    data class Approve(val task: Task, val day: String, val on: Boolean) : Press {
        override val path = "todo"
        override val fields = mapOf(
            "todo" to if (on) "approve" else "send-back",
            "task" to task.id,
            "day" to day,
        )
    }

    /** Has the laptop ask the study app what there is to choose from. */
    data object StudyLook : Press {
        override val path = "study"
        override val fields = mapOf("study" to "look")
    }

    /**
     * What adding `picks` would do; nothing is changed. `list` is the [StudyList.at] of the list
     * the parent ticked them in. `opens`: a finished task is approved by itself.
     */
    data class StudyTry(
        val day: String,
        val list: String,
        val picks: List<String>,
        val opens: Boolean,
    ) : Press {
        override val path = "study"
        override val fields = mapOf(
            "study" to "try",
            "day" to day,
            "list" to list,
            "picks" to picks.joinToString(","),
            "opens" to if (opens) "1" else "0",
        )
    }

    /** Adds what was tried. The laptop refuses it when that would no longer do what `preview` says. */
    data class StudyAdd(val tried: StudyTry, val preview: Preview) : Press {
        override val path = "study"
        override val fields = tried.fields + mapOf("study" to "add", "counts_from" to preview.countsFrom)
    }

    data class StudyRemove(val task: StudyTask, val day: String) : Press {
        override val path = "study"
        override val fields = mapOf("study" to "remove", "day" to day, "task" to task.id)
    }

    data class TaskTry(val day: String, val title: String, val every: String, val start: String) : Press {
        override val path = "tasks"
        override val fields = mapOf(
            "do" to "try", "day" to day, "title" to title, "every" to every, "start" to start,
        )
    }

    data class TaskAdd(val tried: TaskTry, val preview: TaskPreview) : Press {
        override val path = "tasks"
        override val fields = tried.fields + mapOf(
            "do" to "add", "task" to preview.id, "title" to preview.title,
            "counts_from" to preview.holdsFrom, "enforced" to if (preview.enforced) "1" else "0",
        )
    }

    data class TaskRemove(val id: String, val title: String, val day: String) : Press {
        override val path = "tasks"
        override val fields = mapOf("do" to "remove", "day" to day, "task" to id)
    }

    data class OpenUntil(val until: LocalTime) : Press {
        override val path = "extra"
        override val fields = mapOf("until" to until.hhmm())
    }
}

internal const val SCHOOL = "school"
internal const val FREE = "free"
internal const val BREAK = "break"
internal const val BEDTIME = "bedtime"
internal const val SCHEDULE = "schedule"
internal const val END_BREAK = "end-break"
internal const val BLOCK = "block"
internal const val ALLOW = "allow"
internal const val USUAL = "usual"

// --- text and addresses ------------------------------------------------------

private val HHMM = DateTimeFormatter.ofPattern("HH:mm", Locale.ROOT)

internal fun LocalTime.hhmm(): String = format(HHMM)

/** "2027-01-11T16:23:00" -> "16:23"; whatever is no time gives "". */
internal fun clock(stamp: String): String = parseStamp(stamp)?.toLocalTime()?.hhmm().orEmpty()

internal fun parseStamp(stamp: String): LocalDateTime? =
    runCatching { LocalDateTime.parse(stamp.take(19)) }.getOrNull()

internal fun State.clock(): OffsetDateTime? = runCatching { OffsetDateTime.parse(now) }.getOrNull()

/** The time of `stamp`, with its date in front when that is not `today`. */
internal fun seen(stamp: String, today: String): String {
    val day = parseDate(stamp.take(10)) ?: return ""
    val time = clock(stamp)
    return if (time.isEmpty() || stamp.startsWith(today)) time
    else day.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM)) + ", " + time
}

internal fun parseDate(day: String): LocalDate? = runCatching { LocalDate.parse(day) }.getOrNull()

internal fun parseTime(text: String?): LocalTime? =
    runCatching { LocalTime.parse(text.orEmpty()) }.getOrNull()

/** What a title from the child's screen may take up here; it is their text, not ours. */
internal fun childText(text: String): String =
    text.filterNot { it.isISOControl() || it.category == CharCategory.FORMAT }.trim().let {
        if (it.codePointCount(0, it.length) <= 200) it else it.substring(0, it.offsetByCodePoints(0, 200)) + "…"
    }

/** What the parent typed as the address, as the base of all requests. Null when unusable. */
internal fun parseAddress(text: String): HttpUrl? {
    val typed = text.trim()
    if (typed.isEmpty() || typed.startsWith("http://", ignoreCase = true)) return null
    val bare = if (typed.startsWith("https://", ignoreCase = true)) typed.drop(8) else typed
    if ('@' in bare || "://" in bare) return null
    val url = "https://$bare".toHttpUrlOrNull() ?: return null
    return HttpUrl.Builder().scheme("https").host(url.host).port(url.port).build()
}

/** The value of Host, and of Origin after "https://": a port only when it is not 443. */
internal fun HttpUrl.authority(): String {
    val name = if (':' in host) "[$host]" else host
    return if (port == 443) name else "$name:$port"
}

/** "3F2A 91C4 07BE 55D0 A1E9": what the parent compares when pairing. */
internal fun phoneCode(pin: String): String = pin.take(20).uppercase(Locale.ROOT).chunked(4).joinToString(" ")
