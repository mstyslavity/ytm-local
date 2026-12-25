package com.local.ytmplayer

import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.BaseAudioProcessor
import androidx.media3.common.util.UnstableApi
import org.json.JSONArray
import org.json.JSONObject
import java.nio.ByteBuffer
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.ln
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Pure-Kotlin 16-Band ISO R10/2 Studio EQ + Preamp + Balance + Glue Bus Compressor +
 * Brickwall Master Limiter + 44-Band Live Spectrum analyzer for Media3 ExoPlayer.
 */
@OptIn(UnstableApi::class)
class DspAudioProcessor : BaseAudioProcessor() {

    companion object {
        val EQ_FREQS = floatArrayOf(
            20f, 32f, 50f, 80f, 125f, 200f, 315f, 500f,
            800f, 1250f, 2000f, 3150f, 5000f, 8000f, 12500f, 16000f
        )
        const val NUM_BANDS = 16
        const val FFT_SIZE = 256
        const val SPECTRUM_BARS = 44
    }

    data class DspConfig(
        val version: Long = 0L,
        val eqOn: Boolean = true,
        val gains: FloatArray = FloatArray(NUM_BANDS) { 0f },
        val preampDb: Float = 0f,
        val pan: Float = 0f,
        val compressor: Boolean = false,
        val compThresh: Float = -18f,
        val compRatio: Float = 3.0f,
        val compKnee: Float = 12f,
        val compAttackMs: Float = 10f,
        val compReleaseMs: Float = 180f,
        val compMakeupDb: Float = 2.0f,
        val limiterOn: Boolean = true,
        val limiterCeiling: Float = -0.5f,
    )

    @Volatile
    private var config: DspConfig = DspConfig()
    private var configVersionCounter: Long = 0L
    private var appliedVersion: Long = -1L
    private var coeffSampleRate: Int = 0

    // Audio format state
    private var sampleRate: Int = 48000
    private var channelCount: Int = 2
    private var isFloatEncoding: Boolean = false

    // Double precision Direct Form II Transposed biquad state (transparent at 20Hz-16kHz)
    private val b0 = DoubleArray(NUM_BANDS) { 1.0 }
    private val b1 = DoubleArray(NUM_BANDS) { 0.0 }
    private val b2 = DoubleArray(NUM_BANDS) { 0.0 }
    private val a1 = DoubleArray(NUM_BANDS) { 0.0 }
    private val a2 = DoubleArray(NUM_BANDS) { 0.0 }
    private val z1 = Array(8) { DoubleArray(NUM_BANDS) }
    private val z2 = Array(8) { DoubleArray(NUM_BANDS) }

    // Dynamics envelope & reduction tracking
    private var compEnvDb: Double = -96.0
    private var limEnvDb: Double = -96.0

    @Volatile
    var latestGrDb: Float = 0f
        private set

    // Preallocated spectrum ring buffer & FFT scratch arrays
    private val ring = FloatArray(FFT_SIZE)
    private var ringIdx: Int = 0
    private val fftRe = DoubleArray(FFT_SIZE)
    private val fftIm = DoubleArray(FFT_SIZE)
    private val hannWindow = DoubleArray(FFT_SIZE) { i ->
        0.5 * (1.0 - cos(2.0 * PI * i / (FFT_SIZE - 1)))
    }
    private val smoothBars = FloatArray(SPECTRUM_BARS)

    fun updateFromJson(rawJson: String) {
        try {
            val obj = JSONObject(rawJson)
            val arr = obj.optJSONArray("gains")
            val g = FloatArray(NUM_BANDS) { idx ->
                val v = if (arr != null && idx < arr.length()) arr.optDouble(idx, 0.0).toFloat() else 0f
                v.coerceIn(-12f, 12f)
            }
            configVersionCounter += 1L
            config = DspConfig(
                version = configVersionCounter,
                eqOn = obj.optBoolean("eqOn", true),
                gains = g,
                preampDb = obj.optDouble("preampDb", 0.0).toFloat().coerceIn(-12f, 12f),
                pan = obj.optDouble("pan", 0.0).toFloat().coerceIn(-1f, 1f),
                compressor = obj.optBoolean("compressor", false),
                compThresh = obj.optDouble("compThresh", -18.0).toFloat().coerceIn(-40f, 0f),
                compRatio = obj.optDouble("compRatio", 3.0).toFloat().coerceIn(1.5f, 12f),
                compKnee = obj.optDouble("compKnee", 12.0).toFloat().coerceIn(0f, 30f),
                compAttackMs = obj.optDouble("compAttackMs", 10.0).toFloat().coerceIn(1f, 100f),
                compReleaseMs = obj.optDouble("compReleaseMs", 180.0).toFloat().coerceIn(40f, 800f),
                compMakeupDb = obj.optDouble("compMakeupDb", 2.0).toFloat().coerceIn(0f, 12f),
                limiterOn = obj.optBoolean("limiterOn", true),
                limiterCeiling = obj.optDouble("limiterCeiling", -0.5).toFloat().coerceIn(-3.0f, -0.1f),
            )
        } catch (_: Throwable) {
        }
    }

    private fun recomputeCoefficients(cfg: DspConfig, fs: Int) {
        val sr = fs.coerceAtLeast(8000).toDouble()
        for (i in 0 until NUM_BANDS) {
            val gainDb = if (cfg.eqOn) cfg.gains[i].toDouble() else 0.0
            if (abs(gainDb) < 0.01) {
                b0[i] = 1.0; b1[i] = 0.0; b2[i] = 0.0
                a1[i] = 0.0; a2[i] = 0.0
                continue
            }
            val fc = min(EQ_FREQS[i].toDouble(), sr * 0.45)
            val w0 = 2.0 * PI * fc / sr
            val cosW0 = cos(w0)
            val sinW0 = sin(w0)
            val A = 10.0.pow(gainDb / 40.0)
            val q = if (i == 0 || i == NUM_BANDS - 1) 0.707 else 2.1
            val alpha = sinW0 / (2.0 * q)

            var tb0: Double
            var tb1: Double
            var tb2: Double
            var ta0: Double
            var ta1: Double
            var ta2: Double

            if (i == 0) {
                // LowShelf at 20 Hz
                val twoSqrtA = 2.0 * sqrt(max(A, 1e-6)) * alpha
                tb0 = A * ((A + 1.0) - (A - 1.0) * cosW0 + twoSqrtA)
                tb1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cosW0)
                tb2 = A * ((A + 1.0) - (A - 1.0) * cosW0 - twoSqrtA)
                ta0 = (A + 1.0) + (A - 1.0) * cosW0 + twoSqrtA
                ta1 = -2.0 * ((A - 1.0) + (A + 1.0) * cosW0)
                ta2 = (A + 1.0) + (A - 1.0) * cosW0 - twoSqrtA
            } else if (i == NUM_BANDS - 1) {
                // HighShelf at 16 kHz
                val twoSqrtA = 2.0 * sqrt(max(A, 1e-6)) * alpha
                tb0 = A * ((A + 1.0) + (A - 1.0) * cosW0 + twoSqrtA)
                tb1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cosW0)
                tb2 = A * ((A + 1.0) + (A - 1.0) * cosW0 - twoSqrtA)
                ta0 = (A + 1.0) - (A - 1.0) * cosW0 + twoSqrtA
                ta1 = 2.0 * ((A - 1.0) - (A + 1.0) * cosW0)
                ta2 = (A + 1.0) - (A - 1.0) * cosW0 - twoSqrtA
            } else {
                // Peaking EQ
                tb0 = 1.0 + alpha * A
                tb1 = -2.0 * cosW0
                tb2 = 1.0 - alpha * A
                ta0 = 1.0 + alpha / A
                ta1 = -2.0 * cosW0
                ta2 = 1.0 - alpha / A
            }

            if (abs(ta0) < 1e-12) ta0 = 1.0
            b0[i] = tb0 / ta0
            b1[i] = tb1 / ta0
            b2[i] = tb2 / ta0
            a1[i] = ta1 / ta0
            a2[i] = ta2 / ta0
        }
        appliedVersion = cfg.version
        coeffSampleRate = fs
    }

    override fun onConfigure(inputAudioFormat: AudioProcessor.AudioFormat): AudioProcessor.AudioFormat {
        val enc = inputAudioFormat.encoding
        if (enc != C.ENCODING_PCM_16BIT && enc != C.ENCODING_PCM_FLOAT) {
            throw AudioProcessor.UnhandledAudioFormatException(inputAudioFormat)
        }
        if (inputAudioFormat.channelCount < 1 || inputAudioFormat.channelCount > 8) {
            throw AudioProcessor.UnhandledAudioFormatException(inputAudioFormat)
        }
        sampleRate = inputAudioFormat.sampleRate.coerceAtLeast(8000)
        channelCount = inputAudioFormat.channelCount
        isFloatEncoding = (enc == C.ENCODING_PCM_FLOAT)
        appliedVersion = -1L
        return inputAudioFormat
    }

    override fun onFlush() {
        for (ch in z1.indices) {
            z1[ch].fill(0.0)
            z2[ch].fill(0.0)
        }
        compEnvDb = -96.0
        limEnvDb = -96.0
        latestGrDb = 0f
    }

    override fun onReset() {
        onFlush()
        ring.fill(0f)
        smoothBars.fill(0f)
    }

    override fun queueInput(inputBuffer: ByteBuffer) {
        val remaining = inputBuffer.remaining()
        if (remaining == 0) return

        val cfg = config
        if (appliedVersion != cfg.version || coeffSampleRate != sampleRate) {
            recomputeCoefficients(cfg, sampleRate)
        }

        val out = replaceOutputBuffer(remaining)
        val chs = channelCount
        val bytesPerSample = if (isFloatEncoding) 4 else 2
        val frameSize = bytesPerSample * chs
        val frameCount = remaining / frameSize

        val preampLin = 10.0.pow(cfg.preampDb / 20.0)
        val pan = cfg.pan.toDouble().coerceIn(-1.0, 1.0)
        val panL = if (pan > 0.0) 1.0 - pan else 1.0
        val panR = if (pan < 0.0) 1.0 + pan else 1.0

        val sr = sampleRate.toDouble()
        val compAtk = exp(-1.0 / max(1.0, sr * cfg.compAttackMs / 1000.0))
        val compRel = exp(-1.0 / max(1.0, sr * cfg.compReleaseMs / 1000.0))
        val limAtk = exp(-1.0 / max(1.0, sr * 0.0005))
        val limRel = exp(-1.0 / max(1.0, sr * 0.050))

        val compOn = cfg.compressor
        val cThresh = cfg.compThresh.toDouble()
        val cRatio = cfg.compRatio.toDouble()
        val cKnee = cfg.compKnee.toDouble()
        val cMakeup = cfg.compMakeupDb.toDouble()
        val limOn = cfg.limiterOn
        val lCeil = cfg.limiterCeiling.toDouble()

        val eqActive = cfg.eqOn && cfg.gains.any { abs(it) >= 0.01f }
        var lastTotalGr = 0.0
        val frameBuf = DoubleArray(chs)

        for (f in 0 until frameCount) {
            var peakFrame = 0.0
            for (ch in 0 until chs) {
                var x = if (isFloatEncoding) {
                    inputBuffer.getFloat().toDouble()
                } else {
                    inputBuffer.getShort().toDouble() / 32768.0
                }
                x *= preampLin

                if (eqActive) {
                    val chZ1 = z1[ch]
                    val chZ2 = z2[ch]
                    for (b in 0 until NUM_BANDS) {
                        val b0b = b0[b]
                        if (b0b == 1.0 && b1[b] == 0.0 && a1[b] == 0.0) continue
                        val y = b0b * x + chZ1[b]
                        chZ1[b] = b1[b] * x - a1[b] * y + chZ2[b]
                        chZ2[b] = b2[b] * x - a2[b] * y
                        x = y
                    }
                }

                if (chs >= 2) {
                    if (ch == 0) x *= panL
                    else if (ch == 1) x *= panR
                }

                val ax = abs(x)
                if (ax > peakFrame) peakFrame = ax
                frameBuf[ch] = x
            }

            var dynGain = 1.0
            var grDb = 0.0

            if (compOn || limOn) {
                val lvlDb = if (peakFrame > 1e-7) 20.0 * log10(peakFrame) else -140.0

                if (compOn) {
                    compEnvDb = if (lvlDb > compEnvDb) {
                        compAtk * compEnvDb + (1.0 - compAtk) * lvlDb
                    } else {
                        compRel * compEnvDb + (1.0 - compRel) * lvlDb
                    }
                    val over = compEnvDb - cThresh
                    val compGr = if (cKnee > 0.0 && 2.0 * over > -cKnee && 2.0 * over < cKnee) {
                        val d = over + cKnee / 2.0
                        ((1.0 / cRatio - 1.0) * d * d) / (2.0 * cKnee)
                    } else if (over > 0.0) {
                        (cThresh + over / cRatio) - compEnvDb
                    } else {
                        0.0
                    }
                    dynGain *= 10.0.pow((compGr + cMakeup) / 20.0)
                    grDb += compGr
                }

                if (limOn) {
                    val postCompDb = lvlDb + (if (compOn) grDb + cMakeup else 0.0)
                    limEnvDb = if (postCompDb > limEnvDb) {
                        limAtk * limEnvDb + (1.0 - limAtk) * postCompDb
                    } else {
                        limRel * limEnvDb + (1.0 - limRel) * postCompDb
                    }
                    val limOver = limEnvDb - lCeil
                    if (limOver > 0.0) {
                        val limGr = -limOver * 0.95
                        dynGain *= 10.0.pow(limGr / 20.0)
                        grDb += limGr
                    }
                }
            }
            lastTotalGr = grDb

            var monoSum = 0.0
            for (ch in 0 until chs) {
                val sample = (frameBuf[ch] * dynGain).coerceIn(-1.0, 1.0)
                monoSum += sample
                if (isFloatEncoding) {
                    out.putFloat(sample.toFloat())
                } else {
                    val i16 = (sample * 32767.0).toInt().coerceIn(-32768, 32767)
                    out.putShort(i16.toShort())
                }
            }

            // Capture mono sample every 2 frames to cover lower bass nicely in 256-pt FFT
            if ((f and 1) == 0) {
                ring[ringIdx] = (monoSum / chs).toFloat()
                ringIdx = (ringIdx + 1) and (FFT_SIZE - 1)
            }
        }

        latestGrDb = lastTotalGr.toFloat()
        out.flip()
    }

    /**
     * Compute on-demand 44-bar log spectrum + live gain reduction JSON (~20fps polled when FX tab open).
     */
    fun getMetricsJson(): String {
        val snapIdx = ringIdx
        for (i in 0 until FFT_SIZE) {
            val s = ring[(snapIdx + i) and (FFT_SIZE - 1)].toDouble()
            fftRe[i] = s * hannWindow[i]
            fftIm[i] = 0.0
        }
        fft256(fftRe, fftIm)

        val barsArr = JSONArray()
        val maxBin = (FFT_SIZE / 2) - 1
        for (b in 0 until SPECTRUM_BARS) {
            // Log-like spacing across bins 1..96 (maps ~40Hz..14kHz nicely)
            val fIdx0 = 1 + ((b.toDouble() / SPECTRUM_BARS).pow(1.45) * (maxBin * 0.72)).toInt()
            val fIdx1 = max(fIdx0 + 1, 1 + (((b + 1).toDouble() / SPECTRUM_BARS).pow(1.45) * (maxBin * 0.72)).toInt())
            var peakMag = 0.0
            for (k in fIdx0 until min(fIdx1 + 1, maxBin)) {
                val mag = sqrt(fftRe[k] * fftRe[k] + fftIm[k] * fftIm[k]) / (FFT_SIZE * 0.28)
                if (mag > peakMag) peakMag = mag
            }
            val dbNorm = if (peakMag > 1e-5) ((20.0 * log10(peakMag) + 64.0) / 64.0).coerceIn(0.0, 1.0) else 0.0
            val targetByte = (dbNorm * 255.0).toFloat()
            smoothBars[b] = smoothBars[b] * 0.45f + targetByte * 0.55f
            barsArr.put(smoothBars[b].toInt().coerceIn(0, 255))
        }

        return JSONObject().apply {
            put("gr", latestGrDb.toDouble())
            put("bars", barsArr)
        }.toString()
    }

    private fun fft256(re: DoubleArray, im: DoubleArray) {
        val n = FFT_SIZE
        var j = 0
        for (i in 1 until n) {
            var bit = n shr 1
            while ((j and bit) != 0) {
                j = j xor bit
                bit = bit shr 1
            }
            j = j xor bit
            if (i < j) {
                val tr = re[i]; re[i] = re[j]; re[j] = tr
                val ti = im[i]; im[i] = im[j]; im[j] = ti
            }
        }
        var len = 2
        while (len <= n) {
            val ang = -2.0 * PI / len
            val wlenRe = cos(ang)
            val wlenIm = sin(ang)
            var i = 0
            while (i < n) {
                var wRe = 1.0
                var wIm = 0.0
                for (k in 0 until (len shr 1)) {
                    val uRe = re[i + k]
                    val uIm = im[i + k]
                    val idx = i + k + (len shr 1)
                    val vRe = re[idx] * wRe - im[idx] * wIm
                    val vIm = re[idx] * wIm + im[idx] * wRe
                    re[i + k] = uRe + vRe
                    im[i + k] = uIm + vIm
                    re[idx] = uRe - vRe
                    im[idx] = uIm - vIm
                    val nextWRe = wRe * wlenRe - wIm * wlenIm
                    wIm = wRe * wlenIm + wIm * wlenRe
                    wRe = nextWRe
                }
                i += len
            }
            len = len shl 1
        }
    }
}
