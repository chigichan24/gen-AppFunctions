package com.example.notes

import androidx.appfunctions.AppFunctionContext
import androidx.appfunctions.AppFunctionElementNotFoundException
import androidx.appfunctions.AppFunctionSerializable
import androidx.appfunctions.service.AppFunction

/** A note. */
@AppFunctionSerializable(isDescribedByKDoc = true)
data class Note(
    /** The note's id. */
    val id: Int,
    /** The note's title. */
    val title: String,
)

/** The same small notes app that tests/fake_adb.py plays, as a real app. */
class NoteFunctions {
    /**
     * Create a note with a title. Returns the note.
     *
     * @param title The note's title.
     */
    @AppFunction(isDescribedByKDoc = true)
    suspend fun createNote(appFunctionContext: AppFunctionContext, title: String): Note =
        synchronized(notes) {
            Note(nextId++, title).also { notes += it }
        }

    /**
     * Delete the note with this id.
     *
     * @param id The note's id.
     */
    @AppFunction(isDescribedByKDoc = true)
    suspend fun deleteNote(appFunctionContext: AppFunctionContext, id: Int) {
        synchronized(notes) {
            if (!notes.removeIf { it.id == id }) throw AppFunctionElementNotFoundException("no note $id")
        }
    }

    private companion object {
        // Kept for the life of the process, enough to check calls with.
        val notes = mutableListOf<Note>()
        var nextId = 1
    }
}
