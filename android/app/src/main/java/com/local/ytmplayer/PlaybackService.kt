package com.local.ytmplayer

import android.content.Context
import android.content.Intent
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.audiofx.LoudnessEnhancer
import android.net.Uri
import android.os.Binder
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import androidx.annotation.OptIn
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.hls.HlsMediaSource
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.exoplayer.source.MediaSource
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import org.json.JSONArray
import org.json.JSONObject

@OptIn(UnstableApi::class)
class PlaybackService : MediaSessionService() {

    inner class LocalBinder : Binder() {
        fun getService(): PlaybackService = this@PlaybackService
    }

    private val binder = LocalBinder()
    private val mainHandler = Handler(Looper.getMainLooper())

    private var playerA: ExoPlayer? = null
    private var playerB: ExoPlayer? = null
    private val dspA = DspAudioProcessor()
    private val dspB = DspAudioProcessor()
    private var activeIsA: Boolean = true
    private var mediaSession: MediaSession? = null

    private var enhancerA: LoudnessEnhancer? = null
    private var enhancerB: LoudnessEnhancer? = null

    private var audioManager: AudioManager? = null
    private var preferredDeviceId: Int = 0
    private var baseVolume: Float = 0.9f
    private var crossfadeSec: Float = 0f
    private var normalizeEnabled: Boolean = false
    private var normalizeGainMb: Int = 900
    private var playbackSpeed: Float = 1.0f
    private var currentTrackKey: String = ""
    private var crossfadeRunnable: Runnable? = null

    private var eventCallback: ((JSONObject) -> Unit)? = null
    private var devicesCallback: (() -> Unit)? = null

    private val deviceCallback = object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(addedDevices: Array<out AudioDeviceInfo>?) {
            devicesCallback?.invoke()
        }

        override fun onAudioDevicesRemoved(removedDevices: Array<out AudioDeviceInfo>?) {
            devicesCallback?.invoke()
        }
    }

    private val progressRunnable = object : Runnable {
        override fun run() {
            val p = activePlayer()
            if (p != null && p.isPlaying) {
                emitTimeUpdate(p)
            }
            mainHandler.postDelayed(this, 250L)
        }
    }

    private fun activePlayer(): ExoPlayer? = if (activeIsA) playerA else playerB
    private fun inactivePlayer(): ExoPlayer? = if (activeIsA) playerB else playerA

    override fun onCreate() {
        super.onCreate()
        audioManager = getSystemService(AUDIO_SERVICE) as AudioManager
        audioManager?.registerAudioDeviceCallback(deviceCallback, mainHandler)

        val attrs = AudioAttributes.Builder()
            .setUsage(C.USAGE_MEDIA)
            .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
            .build()

        playerA = ExoPlayer.Builder(this, buildDspRenderersFactory(dspA))
            .setAudioAttributes(attrs, true)
            .setHandleAudioBecomingNoisy(true)
            .build().also { attachListener(it, isDeckA = true) }

        playerB = ExoPlayer.Builder(this, buildDspRenderersFactory(dspB))
            .setAudioAttributes(attrs, false)
            .setHandleAudioBecomingNoisy(false)
            .build().also { attachListener(it, isDeckA = false) }

        mediaSession = MediaSession.Builder(this, playerA!!).build()
        mainHandler.post(progressRunnable)
    }

    private fun buildDspRenderersFactory(dsp: DspAudioProcessor): DefaultRenderersFactory {
        return object : DefaultRenderersFactory(this) {
            override fun buildAudioSink(
                context: Context,
                enableFloatOutput: Boolean,
                enableAudioTrackPlaybackParams: Boolean,
            ): AudioSink {
                return DefaultAudioSink.Builder(context)
                    .setEnableFloatOutput(enableFloatOutput)
                    .setEnableAudioTrackPlaybackParams(enableAudioTrackPlaybackParams)
                    .setAudioProcessors(arrayOf(dsp))
                    .build()
            }
        }
    }

    private fun attachListener(p: ExoPlayer, isDeckA: Boolean) {
        p.addListener(object : Player.Listener {
            override fun onAudioSessionIdChanged(audioSessionId: Int) {
                attachLoudness(isDeckA, audioSessionId)
            }

            override fun onPlaybackStateChanged(playbackState: Int) {
                if ((isDeckA && !activeIsA) || (!isDeckA && activeIsA)) return
                if (playbackState == Player.STATE_ENDED) {
                    emitJson(JSONObject().apply {
                        put("type", "ended")
                        put("trackKey", currentTrackKey)
                    })
                } else if (playbackState == Player.STATE_READY) {
                    emitState(p)
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                if ((isDeckA && !activeIsA) || (!isDeckA && activeIsA)) return
                emitState(p)
            }

            override fun onPlayerError(error: PlaybackException) {
                if ((isDeckA && !activeIsA) || (!isDeckA && activeIsA)) return
                emitJson(JSONObject().apply {
                    put("type", "error")
                    put("trackKey", currentTrackKey)
                    put("message", error.message ?: "ExoPlayer error (${error.errorCodeName})")
                })
            }
        })
    }

    private fun attachLoudness(isDeckA: Boolean, audioSessionId: Int) {
        if (audioSessionId == C.AUDIO_SESSION_ID_UNSET || audioSessionId == 0) return
        try {
            if (isDeckA) {
                enhancerA?.release()
                enhancerA = LoudnessEnhancer(audioSessionId).apply {
                    setTargetGain(normalizeGainMb)
                    enabled = normalizeEnabled
                }
            } else {
                enhancerB?.release()
                enhancerB = LoudnessEnhancer(audioSessionId).apply {
                    setTargetGain(normalizeGainMb)
                    enabled = normalizeEnabled
                }
            }
        } catch (_: Throwable) {
        }
    }

    fun setCallbacks(onEvent: (JSONObject) -> Unit, onDevicesChanged: () -> Unit) {
        eventCallback = onEvent
        devicesCallback = onDevicesChanged
    }

    private fun emitJson(obj: JSONObject) {
        eventCallback?.invoke(obj)
    }

    private fun emitState(p: Player) {
        emitJson(JSONObject().apply {
            put("type", "state")
            put("trackKey", currentTrackKey)
            put("playing", p.isPlaying)
            put("positionMs", p.currentPosition.coerceAtLeast(0L))
            put("durationMs", p.duration.takeIf { it > 0 } ?: 0L)
        })
    }

    private fun emitTimeUpdate(p: Player) {
        emitJson(JSONObject().apply {
            put("type", "timeupdate")
            put("trackKey", currentTrackKey)
            put("playing", p.isPlaying)
            put("positionMs", p.currentPosition.coerceAtLeast(0L))
            put("durationMs", p.duration.takeIf { it > 0 } ?: 0L)
        })
    }

    private fun buildMediaSource(url: String, mode: String, headersMap: Map<String, String>, meta: MediaMetadata): MediaSource {
        val httpFactory = DefaultHttpDataSource.Factory()
            .setAllowCrossProtocolRedirects(true)
            .setConnectTimeoutMs(10_000)
            .setReadTimeoutMs(25_000)
        if (headersMap.isNotEmpty()) {
            httpFactory.setDefaultRequestProperties(headersMap)
            headersMap["User-Agent"]?.let { httpFactory.setUserAgent(it) }
        }
        val dataSourceFactory = DefaultDataSource.Factory(this, httpFactory)
        val item = MediaItem.Builder()
            .setUri(Uri.parse(url))
            .setMediaMetadata(meta)
            .build()
        return if (mode == "hls" || url.contains(".m3u8", ignoreCase = true)) {
            HlsMediaSource.Factory(httpFactory).createMediaSource(item)
        } else {
            DefaultMediaSourceFactory(dataSourceFactory).createMediaSource(item)
        }
    }

    fun playFromDescriptorJson(rawJson: String) {
        val obj = JSONObject(rawJson)
        val url = obj.getString("url")
        val mode = obj.optString("mode", "proxy")
        val title = obj.optString("title", "Track")
        val artist = obj.optString("artist", "Unknown Artist")
        val album = obj.optString("album", "")
        val artUrl = obj.optString("artworkUrl", "")
        val seekMs = obj.optLong("seekMs", 0L)
        currentTrackKey = obj.optString("trackKey", url)

        if (obj.has("crossfadeSec")) crossfadeSec = obj.optDouble("crossfadeSec", 0.0).toFloat().coerceIn(0f, 12f)
        if (obj.has("normalize")) normalizeEnabled = obj.optBoolean("normalize", false)
        if (obj.has("speed")) playbackSpeed = obj.optDouble("speed", 1.0).toFloat().coerceIn(0.5f, 2.0f)

        val headersMap = mutableMapOf<String, String>()
        val hdrObj = obj.optJSONObject("headers")
        if (hdrObj != null) {
            val keys = hdrObj.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                headersMap[k] = hdrObj.optString(k, "")
            }
        }

        val mediaMetaBuilder = MediaMetadata.Builder()
            .setTitle(title)
            .setArtist(artist)
            .setAlbumTitle(album)
        if (artUrl.startsWith("http")) {
            mediaMetaBuilder.setArtworkUri(Uri.parse(artUrl))
        }
        val mediaSource = buildMediaSource(url, mode, headersMap, mediaMetaBuilder.build())

        mainHandler.post {
            crossfadeRunnable?.let { mainHandler.removeCallbacks(it) }
            val oldPlayer = activePlayer()
            val shouldCrossfade = crossfadeSec >= 0.8f && oldPlayer != null && oldPlayer.isPlaying

            val targetPlayer: ExoPlayer
            if (shouldCrossfade) {
                activeIsA = !activeIsA
                targetPlayer = activePlayer()!!
            } else {
                oldPlayer?.stop()
                oldPlayer?.clearMediaItems()
                targetPlayer = activePlayer()!!
            }

            applyPreferredDeviceToPlayer(targetPlayer, preferredDeviceId)
            targetPlayer.setMediaSource(mediaSource)
            if (seekMs > 0L) targetPlayer.seekTo(seekMs)
            targetPlayer.playbackParameters = PlaybackParameters(playbackSpeed)
            targetPlayer.volume = if (shouldCrossfade) 0.02f else baseVolume
            targetPlayer.prepare()
            targetPlayer.play()

            mediaSession?.player = targetPlayer
            applyLoudnessState()

            if (shouldCrossfade && oldPlayer != null) {
                val totalMs = (crossfadeSec * 1000f).toLong().coerceAtLeast(500L)
                val stepMs = 50L
                val steps = (totalMs / stepMs).toInt().coerceAtLeast(5)
                var step = 0
                val xf = object : Runnable {
                    override fun run() {
                        step++
                        val frac = (step.toFloat() / steps.toFloat()).coerceIn(0f, 1f)
                        try {
                            targetPlayer.volume = baseVolume * frac
                            oldPlayer.volume = baseVolume * (1f - frac)
                        } catch (_: Throwable) {}
                        if (step < steps) {
                            mainHandler.postDelayed(this, stepMs)
                        } else {
                            try {
                                oldPlayer.pause()
                                oldPlayer.stop()
                                oldPlayer.clearMediaItems()
                                oldPlayer.volume = baseVolume
                            } catch (_: Throwable) {}
                        }
                    }
                }
                crossfadeRunnable = xf
                mainHandler.postDelayed(xf, stepMs)
            }
        }
    }

    fun pause() {
        mainHandler.post { activePlayer()?.pause() }
    }

    fun resume() {
        mainHandler.post {
            activePlayer()?.let {
                if (it.playbackState == Player.STATE_IDLE) it.prepare()
                it.play()
            }
        }
    }

    fun stopPlayback() {
        mainHandler.post {
            crossfadeRunnable?.let { mainHandler.removeCallbacks(it) }
            playerA?.apply { pause(); seekTo(0L) }
            playerB?.apply { pause(); stop(); clearMediaItems() }
        }
    }

    fun seekTo(ms: Long) {
        mainHandler.post { activePlayer()?.seekTo(ms.coerceAtLeast(0L)) }
    }

    fun setSpeed(speed: Float) {
        playbackSpeed = speed.coerceIn(0.5f, 2.0f)
        mainHandler.post {
            activePlayer()?.playbackParameters = PlaybackParameters(playbackSpeed)
        }
    }

    fun setVolumeLevel(vol: Float) {
        baseVolume = vol.coerceIn(0f, 1f)
        mainHandler.post { activePlayer()?.volume = baseVolume }
    }

    fun setCrossfadeSeconds(sec: Float) {
        crossfadeSec = sec.coerceIn(0f, 12f)
    }

    fun setNormalize(enabled: Boolean, targetMb: Int = 900) {
        normalizeEnabled = enabled
        normalizeGainMb = targetMb.coerceIn(0, 1500)
        mainHandler.post { applyLoudnessState() }
    }

    fun updateDspFromJson(rawJson: String) {
        dspA.updateFromJson(rawJson)
        dspB.updateFromJson(rawJson)
    }

    fun getDspMetricsJson(): String {
        val activeDsp = if (activeIsA) dspA else dspB
        return activeDsp.getMetricsJson()
    }

    private fun applyLoudnessState() {
        playerA?.audioSessionId?.let { if (enhancerA == null) attachLoudness(true, it) }
        playerB?.audioSessionId?.let { if (enhancerB == null) attachLoudness(false, it) }
        listOfNotNull(enhancerA, enhancerB).forEach {
            try {
                it.setTargetGain(normalizeGainMb)
                it.enabled = normalizeEnabled
            } catch (_: Throwable) {}
        }
    }

    fun getOutputDevicesJson(): String {
        val am = audioManager ?: return "[]"
        val devs = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
        val arr = JSONArray()
        val seenIds = mutableSetOf<Int>()
        for (d in devs) {
            if (!seenIds.add(d.id)) continue
            val (typeLabel, shortLabel) = when (d.type) {
                AudioDeviceInfo.TYPE_BLUETOOTH_A2DP -> "Bluetooth Audio" to "BT A2DP"
                AudioDeviceInfo.TYPE_BLUETOOTH_SCO -> "Bluetooth Voice" to "BT Call"
                AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_BLE_SPEAKER, AudioDeviceInfo.TYPE_BLE_BROADCAST -> "LE Audio" to "BLE"
                AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET -> "Wired Audio" to "Wired"
                AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_USB_DEVICE -> "USB Audio" to "USB"
                AudioDeviceInfo.TYPE_BUILTIN_SPEAKER -> "Phone Speaker" to "Speaker"
                AudioDeviceInfo.TYPE_HDMI, AudioDeviceInfo.TYPE_HDMI_ARC -> "HDMI Output" to "HDMI"
                else -> continue
            }
            val pname = d.productName?.toString()?.trim().orEmpty()
            val dispName = if (pname.isNotEmpty() && !pname.equals("Android", ignoreCase = true)) pname else typeLabel
            arr.put(JSONObject().apply {
                put("id", d.id)
                put("type", d.type)
                put("typeLabel", typeLabel)
                put("shortLabel", if (d.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER) "Speaker" else dispName.take(14))
                put("name", dispName)
                put("label", if (dispName == typeLabel) typeLabel else "$typeLabel: $dispName")
                put("selected", d.id == preferredDeviceId)
            })
        }
        return arr.toString()
    }

    fun setPreferredOutputDevice(deviceId: Int) {
        preferredDeviceId = deviceId
        mainHandler.post {
            playerA?.let { applyPreferredDeviceToPlayer(it, deviceId) }
            playerB?.let { applyPreferredDeviceToPlayer(it, deviceId) }
        }
    }

    private fun applyPreferredDeviceToPlayer(p: ExoPlayer, deviceId: Int) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            val target = if (deviceId == 0) null else audioManager
                ?.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
                ?.firstOrNull { it.id == deviceId }
            p.setPreferredAudioDevice(target)
        }
    }

    override fun onBind(intent: Intent?): IBinder {
        return super.onBind(intent) ?: binder
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? = mediaSession

    override fun onDestroy() {
        mainHandler.removeCallbacks(progressRunnable)
        crossfadeRunnable?.let { mainHandler.removeCallbacks(it) }
        try { audioManager?.unregisterAudioDeviceCallback(deviceCallback) } catch (_: Throwable) {}
        try { enhancerA?.release() } catch (_: Throwable) {}
        try { enhancerB?.release() } catch (_: Throwable) {}
        mediaSession?.release()
        playerA?.release()
        playerB?.release()
        super.onDestroy()
    }
}
