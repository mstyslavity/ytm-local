package com.local.ytmplayer

import android.content.ContentValues
import android.content.Context
import android.media.MediaScannerConnection
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import java.io.File

object MediaExportHelper {
    @Volatile
    private var appContext: Context? = null

    fun init(ctx: Context) {
        appContext = ctx.applicationContext
    }

    @JvmStatic
    fun publishToPublicMusic(localPath: String, subfolder: String = ""): Boolean {
        val ctx = appContext ?: return false
        val src = File(localPath)
        if (!src.isFile) return false

        val ext = src.extension.lowercase()
        val mime = when (ext) {
            "m4a", "mp4" -> "audio/mp4"
            "mp3" -> "audio/mpeg"
            "opus" -> "audio/opus"
            "ogg" -> "audio/ogg"
            "flac" -> "audio/flac"
            "wav" -> "audio/wav"
            "aac" -> "audio/aac"
            "webm" -> "audio/webm"
            "m3u8", "m3u" -> "audio/x-mpegurl"
            "lrc" -> "text/plain"
            else -> "application/octet-stream"
        }
        val isAudio = mime.startsWith("audio/") && ext != "m3u8" && ext != "m3u"
        val cleanSub = subfolder.trim().trim('/', '\\')

        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val resolver = ctx.contentResolver
                val relDir = if (isAudio) {
                    if (cleanSub.isNotEmpty()) "${Environment.DIRECTORY_MUSIC}/YTM_Library/$cleanSub"
                    else "${Environment.DIRECTORY_MUSIC}/YTM_Library"
                } else {
                    if (cleanSub.isNotEmpty()) "${Environment.DIRECTORY_DOWNLOADS}/YTM_Library/$cleanSub"
                    else "${Environment.DIRECTORY_DOWNLOADS}/YTM_Library"
                }
                val tableUri = if (isAudio) {
                    MediaStore.Audio.Media.EXTERNAL_CONTENT_URI
                } else {
                    MediaStore.Downloads.EXTERNAL_CONTENT_URI
                }
                val cv = ContentValues().apply {
                    put(MediaStore.MediaColumns.DISPLAY_NAME, src.name)
                    put(MediaStore.MediaColumns.MIME_TYPE, mime)
                    put(MediaStore.MediaColumns.RELATIVE_PATH, relDir)
                    put(MediaStore.MediaColumns.IS_PENDING, 1)
                }
                val uri = resolver.insert(tableUri, cv) ?: return false
                resolver.openOutputStream(uri)?.use { out ->
                    src.inputStream().use { inp -> inp.copyTo(out) }
                }
                cv.clear()
                cv.put(MediaStore.MediaColumns.IS_PENDING, 0)
                resolver.update(uri, cv, null, null)
                true
            } else {
                MediaScannerConnection.scanFile(ctx, arrayOf(src.absolutePath), arrayOf(mime), null)
                true
            }
        } catch (_: Throwable) {
            try {
                MediaScannerConnection.scanFile(ctx, arrayOf(src.absolutePath), arrayOf(mime), null)
            } catch (_: Throwable) {}
            false
        }
    }
}
