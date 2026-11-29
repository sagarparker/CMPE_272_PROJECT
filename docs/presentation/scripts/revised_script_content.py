slides = [
('MediaMesh', [
"Hello everyone, I am Sagar Parker. Our group name is The Founders, and my teammates are Joel Varghese, Mathew Olickal and Sonit Pradhan. Today, we are presenting MediaMesh, a private media library for searching and managing wildlife photographs and video footage.",
"When an editor needs a photograph for a story, they usually know the scene they want. They may have no idea what the file is called, who uploaded it, or where it sits in the archive.",
"We built MediaMesh to let that editor search private photographs and footage by describing what they need. The application also keeps track of who can contribute media, who can use it, and the credits attached to each asset.",
"To explain the design, we will follow one editorial request through the system: how the media gets into the archive, how we make it searchable, and how the researcher gets access to the result."
], 'Introduce the group members, then explain the problem. Advance to the specific editorial request.'),
('The photo editor\'s brief', [
"The request is: find elephants at a waterhole. The subject is elephants, but the setting matters too. A filename or a species tag alone may not capture that combination.",
"The researcher should be able to enter that request, review relevant photographs or clips, and check the credit and usage information before choosing one. For a video, they should also be able to reach a relevant moment without scrubbing through the entire clip.",
"Behind that workflow, we need both a searchable representation of the media and a way to control access to the original files. The architecture separates those responsibilities."
], 'Point to the photograph, then advance to the architecture diagram.'),
('System architecture', [
"There are two main paths through this diagram. Application requests go through Caddy and nginx to the services inside the deployment. Media transfers go directly between the browser and private Blob Storage using temporary signed links.",
"Spring Boot handles the catalog and access decisions. PostgreSQL stores the application records and search vectors. A background worker processes new uploads, while the Python search API handles researcher queries. Both use the shared embedding service. OpenRouter supplies the caption model, and Prometheus collects operational metrics.",
"The configured deployment uses Docker Compose on one Azure VM, with Azure Blob Storage outside the VM. Local development substitutes Azurite for Blob Storage.",
"Following an incoming request makes the role of each application service easier to see."
], 'Trace the request path first, then the separate media-transfer path.'),
('Application services', [
"A request first reaches the edge service, where Caddy terminates HTTPS. It then reaches the frontend service. nginx serves the React client and proxies API and authentication requests to the appropriate internal service.",
"Keycloak handles Google sign-in and issues access tokens. The backend service runs Spring Boot. It validates the token, checks the user's current database roles, and handles catalog operations, indexing jobs and signed media links.",
"The postgres service stores the asset records, users, jobs and embeddings. Its pgvector extension computes similarity during retrieval. Azure Blob Storage holds the original photographs and videos, along with any playback copies.",
"That covers the request and storage side. The next group of services turns the stored media into something a natural-language query can find."
], 'Follow the service names on the slide rather than reading each description verbatim.'),
('ML and monitoring services', [
"New uploads enter the ML pipeline through ml-worker. It claims a queued job, reads the file, extracts video frames when needed, and requests the embeddings and description.",
"The gemma-embed service hosts EmbeddingGemma 2. It represents photos, frames and text as compatible vectors with 768 dimensions. The ml-api service uses those vectors when a search arrives: it encodes the query, refreshes metadata vectors when necessary, and coordinates ranking and caption verification.",
"Gemma 4 runs through the external OpenRouter API. It describes visual evidence during indexing and checks saved captions during search. Prometheus monitors backend metrics separately from that inference work.",
"We will walk through the indexing steps shortly. First, the user needs permission to contribute or search the media."
], 'Distinguish the local embedding service from the external caption service.'),
('Single sign-on and access control', [
"The workflow begins with Google sign-in through Keycloak. The browser uses the OpenID Connect authorization code flow with PKCE, then sends an access token with its API requests.",
"Spring validates the token and checks the user's current roles in PostgreSQL. The administrator approves uploader and researcher access. Uploaders manage their own assets. Researchers can access the shared library once an asset reaches READY.",
"Opening a media file requires another access check before Spring issues a signed read URL. That URL expires after 60 seconds. Revoking a role blocks new links, while an existing link remains valid until its expiry.",
"With uploader access approved, a contributor can add the photograph our editor needs."
], 'Advance from permission to the upload lifecycle.'),
('How media joins the archive', [
"The contributor starts by creating an asset with its metadata and attribution. Spring records it as UPLOADING and issues a create-only upload link. The browser sends the original file directly to private storage.",
"When the browser reports completion, Spring checks ownership and the stored object's size and type. It moves the asset to PROCESSING and creates an indexing job in the same database transaction.",
"The worker can then process the file independently of the browser request. A successful commit saves the vectors, any generated caption and the READY status together. At that point, the asset can enter researcher search.",
"The important work happens between PROCESSING and READY. For a photograph, that starts with preparing the image and encoding its visual content."
], 'Point to each state as the asset moves through it.'),
('How photographs are indexed', [
"The worker reads the photograph, applies EXIF orientation, converts it to RGB and checks the image limits. It then sends the image to EmbeddingGemma 2.",
"The model produces one normalized visual vector with 768 values. PostgreSQL stores that vector with the asset ID and model version, so search can compare it with a query encoded by the same model.",
"Gemma 4 can also describe the image. During search, the ML API creates or refreshes a separate text vector from the title, authored description, species, location and generated caption. The visual and text vectors provide different evidence for ranking.",
"The original remains in Blob Storage. For video, we use the same visual encoder, but we first need representative images from the clip."
], 'Use the final sentence to move directly into video sampling.'),
('How videos are indexed', [
"FFmpeg checks the video stream and processing limits, then samples frames uniformly across the clip. The default maximum is eight frames, although a short clip may yield fewer.",
"Each sampled frame receives a visual vector. We store it with the video asset ID, model version and decoded timestamp relative to the first video frame. During search, the best matching sampled frame supplies the video's visual score and approximate matching offset.",
"For the description, Gemma 4 receives up to five ordered sampled stills. This gives it evidence from several points in the clip. Audio is outside the index, and an event between sampled frames can be missed.",
"Both photo and video indexing can therefore add generated descriptions. We also need to decide which descriptions to accept and when existing indexing work can be reused."
], 'Keep the eight embedded frames and five caption input stills distinct.'),
('Description quality and index reuse', [
"A generated description can introduce details the media does not support. The caption code checks for specified unsupported patterns and allows one corrective retry. If the second description also fails those grounding checks, the asset can still be indexed without a generated caption. Provider outages follow the job's error and retry path.",
"Once visual vectors are stored, ordinary searches reuse them. Metadata vectors refresh when a fingerprint shows that their source text has changed. Caption verification can also reuse an identical query-and-caption decision from an in-memory cache.",
"Those checks address specific failure modes, so editorial review still matters. Current permissions and filters also apply on every search.",
"We now have the visual vectors and catalog text in place. We can return to the editor's request and see how the system chooses results."
], 'Return to the elephants-at-a-waterhole example.'),
('How a search result earns its place', [
"When the researcher searches for elephants at a waterhole, Spring first selects eligible READY assets using the request's filters. The ML API encodes the query in the same embedding space as the indexed media.",
"PostgreSQL calculates cosine similarity. The ranking score combines 80 percent visual similarity and 20 percent similarity to the metadata text vector. For a video, the visual score comes from its best matching sampled frame.",
"Above the configured cutoff, Gemma 4 checks whether the saved captions support the request and removes unsupported candidates. It checks caption text at this stage. The similarity score is a ranking measure, rather than a probability of correctness.",
"That completes the retrieval path. Supporting that path also means keeping uploads consistent, credentials private and failures manageable."
], 'Point to the 80/20 weighting, then move to operational controls.'),
('Enterprise platform practices', [
"Several implementation choices support the workflow we have just followed. Spring owns authorization and catalog policy. Python services handle inference and background indexing. That keeps the access decision in the public API even when the ML services change.",
"Transactions keep catalog updates and job creation consistent. Worker leases and bounded retries allow background processing to continue, while preventing a stale worker from committing a job it no longer owns.",
"Private storage and short-lived SAS links control media transfer. The Azure deployment uses managed identity for storage access, and hosted AI credentials remain on the server. The repository also defines tests, browser checks and a gate that uses Trivy findings to block detected secrets and CISA KEV matches.",
"The deployment still has one VM as a shared failure domain. We therefore also need to observe the search journey and limit the effect of an unavailable dependency."
], 'Connect the single-VM limitation to the reliability controls on the next slide.'),
('Reliability and observability', [
"We measure search at the Spring public API, including the database and ML work. The configured objective is for 99 percent of valid researcher searches to return HTTP 200 in at most two seconds over a rolling 30-day window. That is the target; establishing compliance requires the corresponding observation history.",
"Slow successful responses, timeouts and dependency failures consume the error budget. Intentional invalid-input and access-denial responses are excluded. Timeouts bound dependency waiting, a five-permit bulkhead limits concurrent ML calls, and a circuit breaker rejects calls while the dependency is unavailable. A rejected search returns 503 and still counts against the objective.",
"Request IDs connect the logs. Prometheus evaluates the budget and burn-rate rules, including the paired one-hour and five-minute alert thresholds. Notification delivery needs a configured receiver.",
"We have now followed the design from upload to retrieval and failure handling. Let's switch to the application and follow the same editorial workflow."
], 'Advance to Live Demo, then switch to the application.'),
('Live Demo', [
"We will start with the contributor's side of the archive, then use researcher access to search and preview the indexed media. As we go, I will point out where the access checks, processing state and search results appear in the application."
], 'Switch to the application. Follow the demo sequence below.'),
('Thank you', [
"We began with an editor looking for elephants at a waterhole. The workflow connects that request to media a contributor has uploaded, indexed and made available through controlled access.",
"The original files stay private. Visual and text vectors support discovery, while the catalog keeps attribution attached to the result. Background jobs handle processing, and the reliability controls make search failures visible and limit repeated calls to an unavailable dependency.",
"That is the purpose of MediaMesh: helping a researcher find and review relevant media while keeping its storage and access under control. Thank you. We are ready for your questions."
], 'Return to the closing slide after the demo. Finish with the original editorial problem.')
]

demo = [
('1. Establish access', 'Action: show the signed-in account and its approved role. Say: "This account has uploader access. Google sign-in identifies the user, and Spring checks the approved role before allowing catalog changes."'),
('2. Follow an asset into the archive', 'Action: open an existing READY asset and show its metadata and attribution. If uploading a small file, explain that indexing continues in the background, then use a prepared READY asset. Say: "This is the asset record behind the file. READY tells us the indexing job has completed and the media can enter researcher search."'),
('3. Return to the editor\'s request', 'Action: use researcher access and enter a query suited to the indexed library, such as "elephants at a waterhole." Show the results and one metadata filter. Say: "Here we are describing the scene. The filter narrows eligible assets, and semantic ranking orders the candidates within that set."'),
('4. Review a result', 'Action: open an image and show its credit and usage information. Say: "The researcher can review the photograph and its attribution together. Preview and download access use temporary signed links to private storage."'),
('5. Show the video equivalent', 'Action: open a prepared indexed video. Start playback, then use Jump to moment. Say: "For a clip, the returned offset comes from the best matching sampled frame. It is an approximate starting point for reviewing the footage."'),
('6. Close the workflow', 'Action: return to the presentation. Say: "That brings us from an attributed upload to a result a researcher can inspect. I will return to the closing slide to bring the design together."'),
]

# Current 12-slide deck with flowchart narration.
slides = [slides[i-1] for i in (1,2,3,6,8,9,10,11,12,13,14,15)]
slides = [(title, [p.replace('elephants at a waterhole', 'elephants near water') for p in paragraphs], cue) for title, paragraphs, cue in slides]
slides[2][1][-1] = "The next step in that request path is access control. Before the contributor uploads anything, Spring needs to know which actions the user is allowed to perform."
slides[4] = ('Photo upload and indexing', [
"Follow this flowchart across the top row, then down and back along the bottom. Spring first checks uploader access, creates the asset record and returns a signed upload URL. The browser uses that URL to send the photo directly to private Blob Storage.",
"After completion, Spring verifies the upload, sets PROCESSING and queues the indexing job in PostgreSQL. The worker claims the job, reads the photo, applies its orientation and converts the pixels to RGB.",
"EmbeddingGemma 2 produces one normalized 768-value visual vector. Gemma 4 separately reads the original photo to generate a caption through OpenRouter. Grounding checks decide whether to accept that description.",
"The worker commits the visual vector, any accepted caption and READY status together in PostgreSQL. The original remains in Blob Storage. A separate vector of catalog text is created or refreshed later during search. For video, the same upload path leads to an extra frame-sampling step."
], 'Follow steps 1 through 8 in arrow order. Gemma 4 reads pixels, not the embedding vector.')
slides[5] = ('Video upload and indexing', [
"The top row follows the same authorized upload path. Spring returns a signed URL, the browser sends the original video to Blob Storage, and completion queues a database job. The worker then checks the video stream, duration and resolution limits.",
"On the lower row, FFmpeg samples up to eight frames by default and preserves their decoded timestamps. EmbeddingGemma 2 creates one 768-value visual vector per sampled frame. For captioning, Gemma 4 receives up to five selected stills in time order.",
"The worker saves frame vectors, timestamps, any accepted caption and READY status together. During search, the best matching sampled frame supplies the video score and approximate jump offset. Audio and events between sampled frames are outside the index.",
"Both photo and video indexing can add generated descriptions. The next slide explains how we check those descriptions and reuse the stored representations."
], 'Trace the same upload sequence first, then FFmpeg, frame embeddings, captions and database commit.')
slides[7] = ('Search and retrieval', [
"Now return to the request: elephants near water. Spring checks researcher access, applies catalog filters and sends eligible READY asset IDs to FastAPI. FastAPI asks EmbeddingGemma 2 to embed the search text itself.",
"It also checks the stored metadata text vectors. Missing or stale vectors are refreshed from the combined title, description, species, location and AI caption, then saved in PostgreSQL in asset_metadata_vectors.",
"Following the arrow down, PostgreSQL executes the similarity SQL. pgvector calculates visual and text similarities, and the SQL ranks assets using 80 percent visual and 20 percent text similarity. For video, the visual score comes from the best sampled frame. Python sends the SQL; the database performs these calculations.",
"FastAPI applies the cutoff. When verification is enabled, Gemma 4 checks the query against saved captions through OpenRouter and filters unsupported candidates. It receives caption text at this stage, not the original media. Spring then adds catalog details and authorizes signed media access for the browser.",
"That completes the path from a private upload to a result the researcher can review. The next slides explain the controls that keep this workflow consistent and observable."
], 'Follow steps 1 through 8. Emphasize the difference between the model creating vectors and PostgreSQL executing similarity calculations.')
demo = [(title, text.replace('elephants at a waterhole', 'elephants near water')) for title, text in demo]

# Description quality slide removed; bridge video directly into search.
slides[5][1][-1] = "The photos and sampled frames are now indexed, with their catalog information attached. We can return to the researcher's request and follow how the system searches those stored representations."
slides = [slide for slide in slides if slide[0] != 'Description quality and index reuse']
