# Wanderer

Wanderer is a local guide for spontaneous travel. Tell it what you feel like doing,
explore nearby places on an intent-filtered map, and change direction as you go.

The Gurugram pilot includes a small, sourced landmark catalogue, location-aware
place matching, a streaming text conversation, place-specific reactions, and
walking or driving routes. While the Android app is visible on an active route,
it can surface an upcoming highlight with optional device speech.

See the [product concept](docs/product_doc.md) and [engineering spec](docs/spec.md)
for the wider product. Real-time conversational voice, screen-off location,
community content, subscriptions, and offline mode are planned.

## Run the pilot locally

Install Python 3.12, [uv](https://docs.astral.sh/uv/), and Docker Compose.

```sh
make infra-up
make seed
cp backend/ai-orchestrator/.env.example backend/ai-orchestrator/.env
make run-ai-orchestrator
```

Fill in the Firebase project for anonymous authentication, a Gemini API key for
the text guide, and a Mapbox access token for directions. Firebase Admin can use
Application Default Credentials or the local credential file path in `.env`.
The catalogue remains browsable when the guide or directions are unavailable.

The API serves its OpenAPI UI at `http://localhost:8081/docs`.
`backend/core-api` contains the existing account endpoints and planned commerce
and community endpoints. It can be run independently with `make run-core-api`.

## Android

Open `android/` in Android Studio, sync Gradle, and install Android SDK 36. Add
these Gradle properties to your local Gradle user configuration. The API key
here is Firebase's Android client key, while Gemini and routing credentials
belong on the server.

```properties
wandererFirebaseProject=your-project-id
wandererFirebaseAppId=your-android-app-id
wandererFirebaseApiKey=your-firebase-client-key
```

Register the `app.wanderer` package and enable anonymous sign-in in that project.
The debug build defaults to `http://10.0.2.2:8081` for the emulator. For a physical
phone with USB debugging, run `adb reverse tcp:8081 tcp:8081` and give the build
`-PwandererApiUrl=http://127.0.0.1:8081`. Release builds require a reachable
HTTPS backend. The map uses MapLibre Native with an OpenFreeMap style by default.
Use `-PwandererMapStyle=https://...` to configure a different tile style.

The pilot displays approximate catalogue pins and route-corridor ETAs.
Venue hours, entrance coordinates, and turn-by-turn navigation are outside this
pilot's coverage.

## Verify

```sh
make lint test
```

To build the Android debug APK and run Android lint and JVM tests:

```sh
cd android
./gradlew assembleDebug testDebugUnitTest lintDebug
```

The integration test uses real PostGIS and Redis plus a scripted Gemini model
and routing response. To include it locally after `make infra-up`:

```sh
WANDERER_TEST_DATABASE_URL=postgresql://wanderer:wanderer@127.0.0.1:5432/wanderer \
WANDERER_TEST_REDIS_URL=redis://127.0.0.1:6379/15 make test
```

The test creates and removes its own temporary database. [Migrations](infra/migrations/README.md)
covers upgrades from the original repository schema.
