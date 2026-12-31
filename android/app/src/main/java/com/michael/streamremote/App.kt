package com.michael.streamremote

import android.app.Application
import java.io.File

/**
 * Records the last uncaught crash to filesDir/crash.log so the UI can show
 * it on next launch — the field-debugging channel when adb isn't available.
 */
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        val log = File(filesDir, "crash.log")
        val prev = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { t, e ->
            runCatching {
                log.writeText("${t.name}: ${e.stackTraceToString()}")
            }
            prev?.uncaughtException(t, e)
        }
    }
}
