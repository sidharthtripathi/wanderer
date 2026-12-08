package app.wanderer

import android.content.Context
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.auth.FirebaseAuth
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.tasks.await
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

data class Position(val lat: Double, val lng: Double) {
    fun toJson() = JSONObject().put("lat", lat).put("lng", lng)
}

data class City(val id: String, val name: String)
data class Place(
    val id: String,
    val name: String,
    val position: Position,
    val description: String?,
    val distance: Int?,
    val source: String?,
    val eta: Int?,
    val reaction: Double?,
)
data class WanderSession(val id: String, val city: String?)
data class GuideRoute(val name: String, val duration: Int, val geometry: List<Position>)

class WandererApi(private val context: Context) {
    private val hostname = BuildConfig.API_URL.trimEnd('/')
    private val client = OkHttpClient.Builder().readTimeout(75, TimeUnit.SECONDS).build()

    private suspend fun token(): String {
        val app = FirebaseApp.getApps(context).firstOrNull() ?: run {
            check(BuildConfig.FIREBASE_PROJECT.isNotBlank() && BuildConfig.FIREBASE_APP_ID.isNotBlank()) {
                "This build needs a Firebase project and app ID."
            }
            FirebaseApp.initializeApp(context, FirebaseOptions.Builder()
                .setProjectId(BuildConfig.FIREBASE_PROJECT)
                .setApplicationId(BuildConfig.FIREBASE_APP_ID)
                .setApiKey(BuildConfig.FIREBASE_API_KEY)
                .build())
        }
        val auth = FirebaseAuth.getInstance(app)
        val user = auth.currentUser ?: auth.signInAnonymously().await().user
        return user?.getIdToken(false)?.await()?.token ?: error("Could not sign in.")
    }

    private suspend fun <T> call(
        path: String,
        method: String = "GET",
        body: JSONObject? = null,
        authenticated: Boolean = true,
        read: suspend (Response) -> T,
    ): T {
        val request = Request.Builder().url("$hostname$path")
        if (authenticated) request.header("Authorization", "Bearer ${token()}")
        val encoded = if (method == "GET") null else {
            (body ?: JSONObject()).toString().toRequestBody("application/json".toMediaType())
        }
        return withContext(Dispatchers.IO) {
            client.newCall(request.method(method, encoded).build()).execute().use { response ->
                if (!response.isSuccessful) {
                    val raw = response.body?.string().orEmpty()
                    val message = runCatching {
                        JSONObject(raw).optJSONObject("error")?.optString("message")
                    }.getOrNull()
                    throw IOException(message ?: "Request failed (${response.code}).")
                }
                read(response)
            }
        }
    }

    suspend fun cities(): List<City> = call("/v1/cities", authenticated = false) { response ->
        JSONArray(response.body!!.string()).objects().map { City(it.getString("id"), it.getString("name")) }
    }

    suspend fun start(city: City?, position: Position?): WanderSession {
        val body = JSONObject()
        if (city != null) body.put("city_id", city.id)
        if (position != null) body.put("user_lat", position.lat).put("user_lng", position.lng)
        return call("/v1/sessions", "POST", body) { response ->
            val json = JSONObject(response.body!!.string())
            WanderSession(json.getString("session_id"), json.optionalString("city"))
        }
    }

    suspend fun places(session: WanderSession): List<Place> =
        call("/v1/sessions/${session.id}/places") { response ->
            JSONObject(response.body!!.string()).getJSONArray("results").objects().map(::parsePlace)
        }

    suspend fun react(session: WanderSession, place: Place, liked: Boolean) =
        call("/v1/sessions/${session.id}/places/${place.id}/reaction",
            "PUT", JSONObject().put("liked", liked)) { Unit }

    suspend fun updateLocation(session: WanderSession, position: Position) =
        call("/v1/sessions/${session.id}/location", "PUT", position.toJson()) { Unit }

    suspend fun route(session: WanderSession, place: Place, walking: Boolean): GuideRoute {
        val body = JSONObject()
            .put("poi_id", place.id)
            .put("profile", if (walking) "walking" else "driving")
        return call("/v1/sessions/${session.id}/route", "POST", body) { response ->
            val json = JSONObject(response.body!!.string())
            val coords = json.getJSONArray("coordinates")
            val geometry = (0 until coords.length()).map {
                val pair = coords.getJSONArray(it)
                Position(pair.getDouble(1), pair.getDouble(0))
            }
            GuideRoute(json.getString("destination_name"), json.getDouble("duration_s").toInt(), geometry)
        }
    }

    suspend fun horizon(session: WanderSession): List<Place> =
        call("/v1/sessions/${session.id}/horizon") { response ->
            JSONObject(response.body!!.string()).getJSONArray("pois").objects().map(::parsePlace)
        }

    suspend fun send(
        session: WanderSession,
        message: String,
        onEvent: (JSONObject) -> Unit,
    ) = call("/v1/sessions/${session.id}/messages", "POST", JSONObject().put("text", message)) { response ->
        val reader = response.body!!.source()
        var done = false
        while (true) {
            val line = reader.readUtf8Line() ?: break
            if (line.startsWith("data: ")) {
                val event = JSONObject(line.removePrefix("data: "))
                withContext(Dispatchers.Main.immediate) { onEvent(event) }
                if (event.optString("type") == "done") {
                    done = true
                    break
                }
            }
        }
        if (!done) throw IOException("The guide was disconnected.")
    }

    suspend fun end(session: WanderSession): String =
        call("/v1/sessions/${session.id}/end", "POST") { response ->
            JSONObject(response.body!!.string()).getString("summary")
        }
}

fun parsePlace(json: JSONObject) = Place(
    id = json.getString("id"),
    name = json.getString("name"),
    position = Position(json.getDouble("lat"), json.getDouble("lng")),
    description = json.optionalString("description"),
    distance = json.optInt("distance_m", -1).takeIf { it >= 0 },
    source = json.optionalString("source_ref"),
    eta = json.optInt("eta_s", -1).takeIf { it >= 0 },
    reaction = json.optDouble("reaction").takeUnless { it.isNaN() },
)

fun JSONArray.objects() = (0 until length()).map { getJSONObject(it) }

private fun JSONObject.optionalString(name: String): String? =
    if (isNull(name)) null else getString(name)
