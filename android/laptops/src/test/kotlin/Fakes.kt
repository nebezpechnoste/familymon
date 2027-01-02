package io.github.nebezpechnoste.familymon

import java.io.File
import java.time.LocalDate
import javax.crypto.KeyGenerator

internal val KID = Laptop("1", "Kid", "192.0.2.10", "ab".repeat(32), "parent", "secret")
internal val SISTER = Laptop("2", "Sister", "192.0.2.11", "cd".repeat(32), "parent", "secret")

internal val STATE = State(
    now = "2027-01-11T16:20:05+01:00",
    date = "2027-01-11",
    limits = Limits(gamesLeftSeconds = 1500.0, gamesLimitSeconds = 5400.0, openUntil = "21:00"),
    control = Control(enabled = true, opensLaptop = true),
    heartbeat = Heartbeat("ok", "active", 12.0),
    secondsPerCategory = mapOf("homework" to 5400.0, "games" to 3900.0),
)

private val RATIO = StudyTheme("Ratio and proportion", 0, 14, 0, "theme:ratio")
private val ALGEBRA = StudyTheme("Algebraic manipulation", 10, 14, 8, "theme:algebra")

internal val STUDY = StudyList(
    READY,
    "2027-01-11T16:20:00+01:00",
    missing = 0,
    weeks = listOf(
        StudyWeek("Week 2", "maths", 28, 28, 24, whyNot = "finished, 24 of 28 right"),
        StudyWeek("Week 3", "maths", 10, 28, 8, "week:ratio", themes = listOf(ALGEBRA, RATIO)),
        StudyWeek("Week 4", "maths", 0, 14, 0, "week:sets", themes = listOf(StudyTheme("Sets", 0, 14, 0, "theme:sets"))),
    ),
    onList = listOf(StudyTask("ab12", "Finish Week 1", 5, 28, 4)),
)

internal val PREVIEW = Preview(
    listOf(NewTask("Finish Week 3", 2, 28, 18, 8)), "2027-01-11", opens = true, minRight = 60, missing = 0,
)

/** A laptop that answers what the test tells it to. */
internal class FakeDashboard(var state: Reply<State> = Reply.Ok(STATE)) : Dashboard {
    var reads = 0
    var onState: suspend () -> Unit = {}
    val presses = mutableListOf<Press>()
    var onPress: suspend () -> Reply<Outcome> = { Reply.Ok(Outcome("ok")) }
    var studies = 0
    var study: Reply<StudyList> = Reply.Ok(STUDY)
    var day: Reply<Day> = Reply.Ok(Day("2027-01-11"))

    override suspend fun state(): Reply<State> {
        reads++
        onState()
        return state
    }

    override suspend fun day(day: LocalDate?) = this.day

    override suspend fun study(): Reply<StudyList> {
        studies++
        return study
    }

    override suspend fun press(press: Press): Reply<Outcome> {
        presses += press
        return onPress()
    }
}

/** A store with a key of its own: the phone's key store does not exist in these tests. */
internal fun testStore(file: File): Store {
    val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    return Store(file) { key }
}
