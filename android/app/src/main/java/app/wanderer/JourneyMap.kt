package app.wanderer

import android.graphics.Color
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.geometry.LatLng
import org.maplibre.android.geometry.LatLngBounds
import org.maplibre.android.maps.MapLibreMap
import org.maplibre.android.maps.MapView
import org.maplibre.android.maps.Style
import org.maplibre.android.style.layers.CircleLayer
import org.maplibre.android.style.layers.LineLayer
import org.maplibre.android.style.layers.PropertyFactory.circleColor
import org.maplibre.android.style.layers.PropertyFactory.circleRadius
import org.maplibre.android.style.layers.PropertyFactory.circleStrokeColor
import org.maplibre.android.style.layers.PropertyFactory.circleStrokeWidth
import org.maplibre.android.style.layers.PropertyFactory.lineColor
import org.maplibre.android.style.layers.PropertyFactory.lineWidth
import org.maplibre.android.style.layers.PropertyFactory.visibility
import org.maplibre.android.style.layers.Property
import org.maplibre.android.style.sources.GeoJsonSource
import org.maplibre.geojson.Feature
import org.maplibre.geojson.FeatureCollection
import org.maplibre.geojson.LineString
import org.maplibre.geojson.Point

@Composable
fun JourneyMap(
    places: List<Place>,
    position: Position?,
    route: GuideRoute?,
    modifier: Modifier = Modifier,
) {
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val view = remember { MapView(context).apply { onCreate(null) } }
    var map by remember { mutableStateOf<MapLibreMap?>(null) }
    var style by remember { mutableStateOf<Style?>(null) }

    DisposableEffect(view, lifecycle) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> view.onStart()
                Lifecycle.Event.ON_RESUME -> view.onResume()
                Lifecycle.Event.ON_PAUSE -> view.onPause()
                Lifecycle.Event.ON_STOP -> view.onStop()
                else -> Unit
            }
        }
        lifecycle.addObserver(observer)
        view.getMapAsync { current ->
            current.setStyle(BuildConfig.MAP_STYLE) { loaded ->
                loaded.layers.filter { it.id.contains("poi", ignoreCase = true) }
                    .forEach { it.setProperties(visibility(Property.NONE)) }
                loaded.addSource(GeoJsonSource("route", collection(emptyList())))
                loaded.addSource(GeoJsonSource("places", collection(emptyList())))
                loaded.addSource(GeoJsonSource("position", collection(emptyList())))
                loaded.addLayer(LineLayer("route-line", "route").withProperties(
                    lineColor(Color.rgb(49, 94, 64)), lineWidth(4f),
                ))
                loaded.addLayer(CircleLayer("place-pins", "places").withProperties(
                    circleColor(Color.rgb(173, 70, 41)), circleRadius(7f),
                    circleStrokeColor(Color.WHITE), circleStrokeWidth(2f),
                ))
                loaded.addLayer(CircleLayer("current-position", "position").withProperties(
                    circleColor(Color.rgb(44, 89, 164)), circleRadius(5f),
                    circleStrokeColor(Color.WHITE), circleStrokeWidth(2f),
                ))
                map = current
                style = loaded
            }
        }
        onDispose {
            lifecycle.removeObserver(observer)
            if (lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) view.onPause()
            if (lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) view.onStop()
            view.onDestroy()
        }
    }

    androidx.compose.runtime.LaunchedEffect(style, places, route) {
        val current = style ?: return@LaunchedEffect
        current.getSourceAs<GeoJsonSource>("places")?.setGeoJson(
            collection(places.map { Feature.fromGeometry(it.position.point()) })
        )
        val path = route?.geometry.orEmpty()
        val line = if (path.size >= 2) {
            listOf(Feature.fromGeometry(LineString.fromLngLats(path.map(Position::point))))
        } else emptyList()
        current.getSourceAs<GeoJsonSource>("route")?.setGeoJson(collection(line))
        val markers = (path + places.map(Place::position) + listOfNotNull(position)).distinct()
        val camera = if (markers.size >= 2) {
            val bounds = LatLngBounds.Builder()
            markers.forEach { bounds.include(LatLng(it.lat, it.lng)) }
            CameraUpdateFactory.newLatLngBounds(bounds.build(), 64)
        } else {
            val center = markers.firstOrNull() ?: Position(28.456, 77.029)
            CameraUpdateFactory.newLatLngZoom(LatLng(center.lat, center.lng), 11.0)
        }
        map?.moveCamera(camera)
    }

    androidx.compose.runtime.LaunchedEffect(style, position) {
        val marker = position?.let { Feature.fromGeometry(it.point()) }
        style?.getSourceAs<GeoJsonSource>("position")?.setGeoJson(collection(listOfNotNull(marker)))
    }
    AndroidView(factory = { view }, modifier = modifier)
}

private fun Position.point(): Point = Point.fromLngLat(lng, lat)

private fun collection(features: List<Feature>): FeatureCollection =
    FeatureCollection.fromFeatures(features)
