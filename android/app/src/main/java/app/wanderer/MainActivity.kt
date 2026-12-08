package app.wanderer

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.speech.tts.TextToSpeech
import android.os.SystemClock
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import org.maplibre.android.MapLibre
import kotlin.coroutines.resume

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        MapLibre.getInstance(this)
        setContent {
            MaterialTheme(
                colorScheme = lightColorScheme(
                    background = Color(0xFFF7F5ED),
                    surface = Color(0xFFF7F5ED),
                    primary = Color(0xFF315E40),
                    secondary = Color(0xFFAD4629),
                ),
            ) { WanderScreen() }
        }
    }
}

@Composable
private fun WanderScreen() {
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val api = remember { WandererApi(context.applicationContext) }
    val scope = rememberCoroutineScope()
    var cities by remember { mutableStateOf(emptyList<City>()) }
    var session by remember { mutableStateOf<WanderSession?>(null) }
    var position by remember { mutableStateOf<Position?>(null) }
    var places by remember { mutableStateOf(emptyList<Place>()) }
    var route by remember { mutableStateOf<GuideRoute?>(null) }
    var selectedPlaceId by remember { mutableStateOf<String?>(null) }
    var prompt by remember { mutableStateOf("") }
    var messages by remember { mutableStateOf(emptyList<Pair<String, String>>()) }
    var response by remember { mutableStateOf("") }
    var notice by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var walking by remember { mutableStateOf(false) }
    var narration by remember { mutableStateOf(false) }
    var speechAvailable by remember { mutableStateOf(false) }
    var speech by remember { mutableStateOf<TextToSpeech?>(null) }

    DisposableEffect(Unit) {
        val engine = TextToSpeech(context) { code -> speechAvailable = code == TextToSpeech.SUCCESS }
        speech = engine
        onDispose { engine.stop(); engine.shutdown() }
    }

    fun launchRequest(block: suspend () -> Unit) {
        if (busy) return
        busy = true
        notice = null
        scope.launch {
            try {
                block()
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                notice = error.message ?: "Wanderer is temporarily unavailable."
            } finally {
                busy = false
            }
        }
    }

    suspend fun start(city: City?, current: Position?) {
        position = current
        val newSession = api.start(city, current)
        session = newSession
        places = api.places(newSession)
    }

    val permissions = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { granted ->
        if (granted.values.any { it }) {
            launchRequest {
                val current = findPosition(context)
                if (current == null) notice = "Location unavailable. Choose a city to browse."
                else {
                    val active = session
                    if (active == null) start(null, current)
                    else {
                        api.updateLocation(active, current)
                        position = current
                        places = api.places(active)
                    }
                }
            }
        } else {
            notice = "Choose a city to browse without location."
        }
    }

    LaunchedEffect(Unit) {
        try {
            cities = api.cities()
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            notice = "Couldn't load cities. Check your connection."
        }
    }

    val shouldSpeak by rememberUpdatedState(narration && speechAvailable)
    LaunchedEffect(route, session) {
        val active = session ?: return@LaunchedEffect
        if (route == null) return@LaunchedEffect
        val guide = NarrationGate()
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                val current = findPosition(context)
                if (current != null) {
                    try {
                        api.updateLocation(active, current)
                        position = current
                        val ahead = api.horizon(active)
                        val highlight = guide.next(ahead, SystemClock.elapsedRealtime())
                        if (highlight != null) {
                            val minutes = (requireNotNull(highlight.eta) + 30) / 60
                            val note = "${highlight.name} is about $minutes minutes ahead."
                            notice = note
                            if (shouldSpeak) {
                                speech?.speak(note, TextToSpeech.QUEUE_FLUSH, null, highlight.id)
                            }
                        }
                    } catch (error: CancellationException) {
                        throw error
                    } catch (_: Exception) {
                        // Retry after the next position sample. Retain the existing map and route.
                    }
                }
                delay(15_000)
            }
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background),
        contentPadding = WindowInsets.safeDrawing.asPaddingValues(),
    ) {
        item {
            Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Wanderer", style = MaterialTheme.typography.displaySmall)
                val active = session
                if (active == null) {
                    Text("Where do you feel like wandering?")
                    Button(onClick = {
                        permissions.launch(arrayOf(
                            Manifest.permission.ACCESS_FINE_LOCATION,
                            Manifest.permission.ACCESS_COARSE_LOCATION,
                        ))
                    }, enabled = !busy) { Text("Use my location") }
                    cities.forEach { city ->
                        OutlinedButton(onClick = { launchRequest { start(city, null) } }, enabled = !busy) {
                            Text("Explore ${city.name}")
                        }
                    }
                    if (cities.isEmpty()) {
                        OutlinedButton(onClick = { launchRequest { cities = api.cities() } }, enabled = !busy) {
                            Text("Reload cities")
                        }
                    }
                } else {
                    Text(active.city ?: "Nearby")
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        if (position == null) {
                            TextButton(onClick = {
                                permissions.launch(arrayOf(
                                    Manifest.permission.ACCESS_FINE_LOCATION,
                                    Manifest.permission.ACCESS_COARSE_LOCATION,
                                ))
                            }, enabled = !busy) { Text("Share location") }
                        }
                        TextButton(onClick = {
                            launchRequest {
                                val summary = api.end(active)
                                speech?.stop()
                                session = null
                                position = null
                                route = null
                                selectedPlaceId = null
                                places = emptyList()
                                messages = emptyList()
                                response = ""
                                notice = summary
                            }
                        }, enabled = !busy) { Text("End wander") }
                    }
                }
                notice?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            }
        }
        val active = session
        if (active != null) {
            item {
                JourneyMap(places, position, route, Modifier.fillMaxWidth().height(270.dp))
            }
            route?.let { currentRoute ->
                item {
                    Row(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("${currentRoute.name} · about ${(currentRoute.duration + 59) / 60} min", Modifier.weight(1f))
                        if (speechAvailable) {
                            FilterChip(selected = narration, onClick = {
                                narration = !narration
                                if (!narration) speech?.stop()
                            }, label = { Text("Spoken highlights") })
                        }
                    }
                }
            }
            items(places, key = { it.id }) { place ->
                Card(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp)) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(place.name, style = MaterialTheme.typography.titleMedium)
                        place.description?.let { Text(it) }
                        place.distance?.let { Text("%.1f km away".format(it / 1000.0)) }
                        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                            TextButton(
                                enabled = !busy,
                                onClick = { selectedPlaceId = if (selectedPlaceId == place.id) null else place.id },
                            ) { Text("Route options") }
                            val source = place.source
                            if (source?.startsWith("https://") == true) {
                                TextButton(onClick = {
                                    val view = Intent(Intent.ACTION_VIEW, Uri.parse(source))
                                    runCatching { context.startActivity(view) }
                                }) { Text("Source") }
                            }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            listOf(true to "Liked it", false to "Didn't enjoy it").forEach { (liked, label) ->
                                val sentiment = if (liked) 1.0 else -1.0
                                FilterChip(
                                    selected = place.reaction == sentiment,
                                    enabled = !busy,
                                    onClick = {
                                        launchRequest {
                                            api.react(active, place, liked)
                                            places = places.map {
                                                if (it.id == place.id) it.copy(reaction = sentiment) else it
                                            }
                                        }
                                    },
                                    label = { Text(label) },
                                )
                            }
                        }
                        if (selectedPlaceId == place.id) {
                            if (position == null) Text("Share your location above to get directions.")
                            else {
                                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                    FilterChip(selected = !walking, onClick = { walking = false }, label = { Text("Drive") })
                                    FilterChip(selected = walking, onClick = { walking = true }, label = { Text("Walk") })
                                }
                                Button(onClick = {
                                    launchRequest { route = api.route(active, place, walking) }
                                }, enabled = !busy) { Text("Show route") }
                            }
                        }
                    }
                }
            }
            items(messages) { (question, answer) ->
                Column(Modifier.padding(horizontal = 20.dp, vertical = 6.dp)) {
                    Text(question, style = MaterialTheme.typography.titleSmall)
                    Text(answer)
                }
            }
            item {
                Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (response.isNotBlank()) Text(response)
                    OutlinedTextField(
                        value = prompt, onValueChange = { prompt = it }, modifier = Modifier.fillMaxWidth(),
                        label = { Text("What are you in the mood for?") }, shape = RoundedCornerShape(16.dp),
                    )
                    Button(onClick = {
                        val question = prompt.trim()
                        launchRequest {
                            speech?.stop()
                            response = ""
                            val candidates = linkedMapOf<String, Place>()
                            var failed = false
                            var retrievedPlaces = false
                            api.send(active, question) { event ->
                                when (event.optString("type")) {
                                    "token" -> response += event.getString("delta")
                                    "tool_result" -> {
                                        if (event.optString("name") == "search_pois") {
                                            event.getJSONObject("result").optJSONArray("results")?.let { results ->
                                                retrievedPlaces = true
                                                results.objects().map(::parsePlace).forEach { candidate ->
                                                    candidates[candidate.id] = candidate
                                                }
                                            }
                                        }
                                    }
                                    "error" -> {
                                        notice = event.getString("message")
                                        failed = true
                                    }
                                }
                            }
                            if (!failed && response.isNotBlank()) {
                                messages = messages + (question to response)
                                if (retrievedPlaces) places = candidates.values.toList()
                                prompt = ""
                            }
                            response = ""
                        }
                    }, enabled = !busy && prompt.isNotBlank()) { Text("Ask the guide") }
                }
            }
        }
    }
}

@SuppressLint("MissingPermission")
private suspend fun findPosition(context: Context): Position? {
    val granted = { permission: String ->
        ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED
    }
    val precise = granted(Manifest.permission.ACCESS_FINE_LOCATION)
    if (!precise && !granted(Manifest.permission.ACCESS_COARSE_LOCATION)) return null

    val manager = context.getSystemService(LocationManager::class.java) ?: return null
    val providers = buildList {
        if (precise) add(LocationManager.GPS_PROVIDER)
        add(LocationManager.NETWORK_PROVIDER)
    }.filter(manager::isProviderEnabled)
    val cached = providers.mapNotNull(manager::getLastKnownLocation).maxByOrNull { it.elapsedRealtimeNanos }
    val freshCache = cached?.takeIf { SystemClock.elapsedRealtimeNanos() - it.elapsedRealtimeNanos < 60_000_000_000L }
    if (freshCache != null) return Position(freshCache.latitude, freshCache.longitude)
    if (Build.VERSION.SDK_INT < 30) return null

    for (provider in providers) {
        val fix = withTimeoutOrNull(5_000) {
            suspendCancellableCoroutine { continuation ->
                val signal = CancellationSignal()
                continuation.invokeOnCancellation { signal.cancel() }
                manager.getCurrentLocation(provider, signal, context.mainExecutor) { location ->
                    if (continuation.isActive) continuation.resume(location)
                }
            }
        }
        if (fix != null) return Position(fix.latitude, fix.longitude)
    }
    return null
}
