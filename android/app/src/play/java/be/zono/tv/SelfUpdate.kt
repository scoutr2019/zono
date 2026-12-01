package be.zono.tv

import android.app.Activity

/** The Play Store edition: Google Play installs updates, the app never does it itself. */
object SelfUpdate {
    const val AVAILABLE = false
    fun start(activity: Activity, url: String, size: Long, report: (String, Int) -> Unit) = report("failed", 0)
}
