-- Public landmark coordinates are approximate map pins, not confirmed entrances.
INSERT INTO cities (id, name, country, centroid, is_seed)
VALUES ('2a829230-2975-4d85-8235-86ae838b3926', 'Gurugram', 'India',
        ST_SetSRID(ST_MakePoint(77.029, 28.456), 4326), TRUE)
ON CONFLICT DO NOTHING;

WITH landmarks (source_ref, name, description, category, vibe_tags, lng, lat) AS (
    VALUES
      ('https://en.wikipedia.org/wiki/Aravali_Biodiversity_Park%2C_Gurgaon',
       'Aravalli Biodiversity Park', 'Restored Aravalli habitat with walking trails.',
       'park', ARRAY['nature', 'quiet', 'scenic', 'walk'], 77.111888, 28.483213),
      ('https://haryanatourism.gov.in/places_of_interest/sultanpur-bird-sanctuary/',
       'Sultanpur National Park', 'Wetland and birdwatching destination outside Gurugram.',
       'park', ARRAY['nature', 'quiet', 'scenic', 'birds', 'drive'], 76.8899, 28.4623),
      ('https://gurugram.gov.in/tourist-place/damdama-lake/',
       'Damdama Lake', 'Lake in the Aravalli foothills south of Gurugram.',
       'lake', ARRAY['nature', 'scenic', 'drive', 'outdoors'], 77.129, 28.304)
)
INSERT INTO pois (source, source_ref, city_id, name, description, category, vibe_tags, location)
SELECT 'curated', landmarks.source_ref, cities.id, landmarks.name, landmarks.description,
       landmarks.category, landmarks.vibe_tags, ST_SetSRID(ST_MakePoint(lng, lat), 4326)
FROM landmarks
JOIN cities ON lower(cities.name) = 'gurugram' AND lower(cities.country) = 'india'
ON CONFLICT DO NOTHING;
