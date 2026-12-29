package io.github.nebezpechnoste.familymon

import java.io.File
import java.time.LocalDate
import javax.crypto.KeyGenerator

val KID = Laptop("1", "Kid", "192.0.2.10", "ab".repeat(32), "parent", "secret")
val SISTER = Laptop("2", "Sister", "192.0.2.11", "cd".repeat(32), "parent", "secret")

val STATE = State(
    date = "2027-01-11",
    limits = Limits(gamesLeftSeconds = 1500.0, gamesLimitSeconds = 5400.0, openUntil = "21:00"),
    control = Control(enabled = true, opensLaptop = true),
    heartbeat = Heartbeat("ok", "active", 12.0),
    secondsPerCategory = mapOf("homework" to 5400.0, "games" to 3900.0),
)

/** A laptop that answers what the test tells it to. */
class FakeDashboard(var state: Reply<State> = Reply.Ok(STATE)) : Dashboard {
    var reads = 0
    val presses = mutableListOf<Press>()
    var onPress: suspend () -> Reply<Outcome> = { Reply.Ok(Outcome("ok")) }
    var day: Reply<Day> = Reply.Ok(Day("2027-01-11"))

    override suspend fun state(): Reply<State> {
        reads++
        return state
    }

    override suspend fun day(day: LocalDate?) = this.day

    override suspend fun press(press: Press): Reply<Outcome> {
        presses += press
        return onPress()
    }
}

/** A store with a key of its own: the phone's key store does not exist in these tests. */
fun testStore(file: File): Store {
    val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    return Store(file) { key }
}
