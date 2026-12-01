package be.zono.tv

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import kotlin.concurrent.thread

/**
 * The zono.be edition updates itself: it downloads the new Zono-TV.apk from GitHub, checks it and hands it to
 * Android's installer, which asks the user to confirm. Checks: the file comes from GitHub over HTTPS, has the size
 * that version.json announced, is Zono (same package), is newer, and is signed with the same key as this app.
 */
object SelfUpdate {
    const val AVAILABLE = true
    private val HOSTS = setOf("github.com", "raw.githubusercontent.com", "objects.githubusercontent.com")
    @Volatile private var busy = false

    fun start(activity: Activity, url: String, size: Long, report: (String, Int) -> Unit) {
        if (busy) return
        busy = true
        thread(name = "zono-update") {
            try {
                val file = download(activity, url, size, report)
                check(activity, file)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !activity.packageManager.canRequestPackageInstalls()) {
                    // once: the user allows Zono to install apps, then chooses "Update" again (the file stays ready)
                    report("permission", 100)
                    activity.runOnUiThread {
                        activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + activity.packageName)))
                    }
                    return@thread
                }
                report("installing", 100)
                val uri = FileProvider.getUriForFile(activity, activity.packageName + ".updates", file)
                activity.runOnUiThread {
                    activity.startActivity(Intent(Intent.ACTION_VIEW)
                        .setDataAndType(uri, "application/vnd.android.package-archive")
                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
                }
            } catch (problem: Exception) {
                report("failed", 0)
            } finally {
                busy = false
            }
        }
    }

    private fun download(activity: Activity, start: String, size: Long, report: (String, Int) -> Unit): File {
        val folder = File(activity.cacheDir, "updates").apply { mkdirs() }
        val file = File(folder, "Zono-TV.apk")
        if (size > 0 && file.length() == size) return file // downloaded before (waiting for the permission)
        var url = URL(start)
        var hops = 0
        while (true) {
            require(url.protocol == "https" && url.host in HOSTS) { "unexpected link" }
            val connection = url.openConnection() as HttpURLConnection
            connection.instanceFollowRedirects = false
            connection.connectTimeout = 20_000
            connection.readTimeout = 60_000
            val code = connection.responseCode
            if (code in 300..399 && hops++ < 6) {
                url = URL(url, connection.getHeaderField("Location") ?: throw IllegalStateException("no redirect"))
                connection.disconnect()
                continue
            }
            require(code == 200) { "HTTP $code" }
            val total = if (size > 0) size else connection.contentLengthLong
            val part = File(folder, "Zono-TV.apk.part")
            var received = 0L
            var shown = -5
            connection.inputStream.use { input ->
                part.outputStream().use { output ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buffer)
                        if (n < 0) break
                        output.write(buffer, 0, n)
                        received += n
                        val percent = if (total > 0) (received * 100 / total).toInt() else 0
                        if (percent >= shown + 5) { shown = percent; report("downloading", percent) }
                    }
                }
            }
            require(size <= 0 || received == size) { "incomplete download" }
            if (!part.renameTo(file)) { part.copyTo(file, overwrite = true); part.delete() }
            return file
        }
    }

    private fun check(activity: Activity, file: File) {
        val pm = activity.packageManager
        val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) PackageManager.GET_SIGNING_CERTIFICATES
                    else @Suppress("DEPRECATION") PackageManager.GET_SIGNATURES
        val update = pm.getPackageArchiveInfo(file.path, flags) ?: throw IllegalStateException("not an app")
        val installed = pm.getPackageInfo(activity.packageName, flags)
        require(update.packageName == activity.packageName) { "not Zono" }
        require(version(update) > version(installed)) { "not newer" }
        require(signers(update) == signers(installed)) { "signed by someone else" }
    }

    @Suppress("DEPRECATION")
    private fun version(info: PackageInfo): Long =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) info.longVersionCode else info.versionCode.toLong()

    @Suppress("DEPRECATION")
    private fun signers(info: PackageInfo): Set<String> {
        val raw = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) info.signingInfo?.apkContentsSigners else info.signatures
        return raw.orEmpty().map { sig -> MessageDigest.getInstance("SHA-256").digest(sig.toByteArray()).joinToString("") { "%02x".format(it) } }.toSet()
    }
}
