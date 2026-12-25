package com.local.ytmplayer

import android.Manifest
import android.annotation.SuppressLint
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.IBinder
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

class MainActivity : AppCompatActivity() {

    private val serverPort = 8765
    private val serverUrl = "http://127.0.0.1:$serverPort/"
    private val healthUrl = "http://127.0.0.1:$serverPort/api/health"

    private lateinit var webView: WebView
    private lateinit var splashLayout: LinearLayout
    private lateinit var statusText: TextView

    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private var playbackService: PlaybackService? = null
    private var serviceBound = false
    private var webReady = false
    private var pendingDspJson: String? = null

    private val serviceConn = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, service: IBinder?) {
            val local = service as? PlaybackService.LocalBinder ?: return
            val svc = local.getService()
            playbackService = svc
            serviceBound = true
            pendingDspJson?.let { svc.updateDspFromJson(it) }
            svc.setCallbacks(
                onEvent = { obj -> dispatchJsEvent("onAndroidPlayerEvent", obj.toString()) },
                onDevicesChanged = { dispatchJsEvent("onAndroidAudioDevicesChanged", "{}") }
            )
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            playbackService = null
            serviceBound = false
        }
    }

    private val fileChooserLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val uris = WebChromeClient.FileChooserParams.parseResult(result.resultCode, result.data)
        filePathCallback?.onReceiveValue(uris)
        filePathCallback = null
    }

    private val permLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { _ -> }

    private fun dispatchJsEvent(fnName: String, jsonArg: String) {
        if (!webReady) return
        runOnUiThread {
            if (::webView.isInitialized) {
                webView.evaluateJavascript("window.$fnName && window.$fnName($jsonArg);", null)
            }
        }
    }

    inner class AndroidBridge {
        @JavascriptInterface
        fun playTrack(metaJson: String) {
            playbackService?.playFromDescriptorJson(metaJson)
        }

        @JavascriptInterface
        fun pause() {
            playbackService?.pause()
        }

        @JavascriptInterface
        fun resume() {
            playbackService?.resume()
        }

        @JavascriptInterface
        fun stop() {
            playbackService?.stopPlayback()
        }

        @JavascriptInterface
        fun seekTo(ms: Long) {
            playbackService?.seekTo(ms)
        }

        @JavascriptInterface
        fun setSpeed(speed: Float) {
            playbackService?.setSpeed(speed)
        }

        @JavascriptInterface
        fun setVolume(vol: Float) {
            playbackService?.setVolumeLevel(vol)
        }

        @JavascriptInterface
        fun setCrossfadeSec(sec: Float) {
            playbackService?.setCrossfadeSeconds(sec)
        }

        @JavascriptInterface
        fun setNormalize(enabled: Boolean, targetMb: Int) {
            playbackService?.setNormalize(enabled, targetMb)
        }

        @JavascriptInterface
        fun setDspConfig(dspJson: String) {
            pendingDspJson = dspJson
            playbackService?.updateDspFromJson(dspJson)
        }

        @JavascriptInterface
        fun getDspMetrics(): String {
            return playbackService?.getDspMetricsJson() ?: "{\"gr\":0,\"bars\":[]}"
        }

        @JavascriptInterface
        fun getOutputDevices(): String {
            return playbackService?.getOutputDevicesJson() ?: "[]"
        }

        @JavascriptInterface
        fun setOutputDevice(deviceId: Int) {
            playbackService?.setPreferredOutputDevice(deviceId)
        }

        @JavascriptInterface
        fun openBluetoothSettings() {
            runOnUiThread {
                try {
                    startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                } catch (_: Exception) {}
            }
        }

        @JavascriptInterface
        fun shareText(title: String, text: String, url: String) {
            runOnUiThread {
                val payload = listOf(text.trim(), url.trim()).filter { it.isNotEmpty() }.joinToString("\n")
                val sendIntent = Intent(Intent.ACTION_SEND).apply {
                    type = "text/plain"
                    putExtra(Intent.EXTRA_SUBJECT, title)
                    putExtra(Intent.EXTRA_TEXT, if (payload.isNotEmpty()) payload else title)
                }
                try {
                    startActivity(Intent.createChooser(sendIntent, title.ifEmpty { "Share" }))
                } catch (_: Exception) {}
            }
        }

        @JavascriptInterface
        fun publishFile(path: String, subfolder: String): Boolean {
            return MediaExportHelper.publishToPublicMusic(path, subfolder)
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        MediaExportHelper.init(applicationContext)
        WebView.setWebContentsDebuggingEnabled(true)
        requestOptionalPermissions()

        val svcIntent = Intent(this, PlaybackService::class.java)
        startService(svcIntent)
        bindService(svcIntent, serviceConn, Context.BIND_AUTO_CREATE)

        val root = FrameLayout(this).apply {
            setBackgroundColor(Color.parseColor("#0D0F14"))
        }
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val sys = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            v.setPadding(sys.left, sys.top, sys.right, sys.bottom)
            insets
        }

        webView = WebView(this).apply {
            visibility = View.INVISIBLE
            setBackgroundColor(Color.parseColor("#0D0F14"))
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                databaseEnabled = true
                mediaPlaybackRequiresUserGesture = false
                allowFileAccess = true
                allowContentAccess = true
                mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
                useWideViewPort = true
                loadWithOverviewMode = true
                cacheMode = WebSettings.LOAD_NO_CACHE
            }
            clearCache(true)
            addJavascriptInterface(AndroidBridge(), "AndroidBridge")
            webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView?, url: String?) {
                    webReady = true
                    super.onPageFinished(view, url)
                }

                override fun shouldOverrideUrlLoading(
                    view: WebView?,
                    request: WebResourceRequest?
                ): Boolean {
                    val uri = request?.url ?: return false
                    if (uri.host == "127.0.0.1" || uri.host == "localhost") {
                        return false
                    }
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, uri))
                    } catch (_: Exception) {
                    }
                    return true
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onShowFileChooser(
                    webView: WebView?,
                    callback: ValueCallback<Array<Uri>>?,
                    params: FileChooserParams?
                ): Boolean {
                    filePathCallback?.onReceiveValue(null)
                    filePathCallback = callback
                    return try {
                        val intent = params?.createIntent() ?: Intent(Intent.ACTION_GET_CONTENT).apply {
                            addCategory(Intent.CATEGORY_OPENABLE)
                            type = "*/*"
                        }
                        fileChooserLauncher.launch(intent)
                        true
                    } catch (_: Exception) {
                        filePathCallback = null
                        false
                    }
                }
            }
        }

        splashLayout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#0D0F14"))
            setPadding(48, 48, 48, 48)
        }

        val titleText = TextView(this).apply {
            text = getString(R.string.app_name)
            setTextColor(Color.WHITE)
            textSize = 20f
            gravity = Gravity.CENTER
        }

        val progress = ProgressBar(this).apply {
            isIndeterminate = true
        }

        statusText = TextView(this).apply {
            text = "Starting local Python backend & Media3 player..."
            setTextColor(Color.parseColor("#A0AAB8"))
            textSize = 14f
            gravity = Gravity.CENTER
            setPadding(0, 24, 0, 0)
        }

        splashLayout.addView(titleText)
        splashLayout.addView(progress)
        splashLayout.addView(statusText)

        root.addView(
            webView,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        root.addView(
            splashLayout,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        setContentView(root)

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (webView.canGoBack()) {
                    webView.goBack()
                } else {
                    moveTaskToBack(true)
                }
            }
        })

        startBackendAndLoad()
    }

    private fun requestOptionalPermissions() {
        val perms = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                perms.add(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
                perms.add(Manifest.permission.BLUETOOTH_CONNECT)
            }
        }
        if (perms.isNotEmpty()) {
            permLauncher.launch(perms.toTypedArray())
        }
    }

    private fun startBackendAndLoad() {
        val dataDir = File(filesDir, "ytm_data").apply { mkdirs() }
        val extMusic = getExternalFilesDir(Environment.DIRECTORY_MUSIC)
        val downloadDir = File(extMusic ?: filesDir, "YTM_Library").apply { mkdirs() }

        thread(name = "ytm-bootstrap", isDaemon = true) {
            try {
                if (!Python.isStarted()) {
                    Python.start(AndroidPlatform(applicationContext))
                }
                val py = Python.getInstance()
                val mod = py.getModule("android_entry")
                mod.callAttr(
                    "start_server",
                    dataDir.absolutePath,
                    downloadDir.absolutePath,
                    serverPort
                )

                var ready = false
                for (i in 0 until 120) {
                    val err = mod.callAttr("get_last_error")?.toString().orEmpty()
                    if (err.isNotEmpty()) {
                        runOnUiThread {
                            statusText.text = "Server error:\n$err"
                        }
                        return@thread
                    }
                    if (isHealthOk()) {
                        ready = true
                        break
                    }
                    Thread.sleep(250)
                }

                runOnUiThread {
                    if (ready) {
                        webView.visibility = View.VISIBLE
                        splashLayout.visibility = View.GONE
                        webView.loadUrl(serverUrl)
                    } else {
                        val err = mod.callAttr("get_last_error")?.toString().orEmpty()
                        statusText.text = if (err.isNotEmpty()) {
                            "Server failed:\n$err"
                        } else {
                            "Timed out waiting for local server on port $serverPort."
                        }
                    }
                }
            } catch (e: Throwable) {
                runOnUiThread {
                    statusText.text = "Failed to start Python backend:\n${e.message}"
                }
            }
        }
    }

    private fun isHealthOk(): Boolean {
        return try {
            val conn = (URL(healthUrl).openConnection() as HttpURLConnection).apply {
                connectTimeout = 500
                readTimeout = 500
                requestMethod = "GET"
            }
            val code = conn.responseCode
            conn.disconnect()
            code == 200
        } catch (_: Exception) {
            false
        }
    }

    override fun onDestroy() {
        if (serviceBound) {
            unbindService(serviceConn)
            serviceBound = false
        }
        super.onDestroy()
    }
}
