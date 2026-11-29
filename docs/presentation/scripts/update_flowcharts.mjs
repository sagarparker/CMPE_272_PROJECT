export function updateFlowcharts({ presentation, input }) {
  const green = '#213E32';
  const muted = '#536958';
  const text = (slide, value, x, y, w, h, size = 21, font = 'Arial', color = green, bold = false) => {
    const shape = slide.shapes.add({ geometry: 'textbox', position: { left: x, top: y, width: w, height: h }, fill: 'none', line: { fill: 'none', width: 0 } });
    shape.text = value;
    shape.text.style = { fontSize: size, typeface: font, color, bold };
    shape.text.insets = 0;
    return shape;
  };
  for (const spec of input.charts) {
    const slide = presentation.resolve(spec.id);
    for (const shape of [...slide.shapes.items]) shape.delete();
    for (const image of [...slide.images.items]) image.delete();
    slide.background.fill = '#F5F5EF';
    text(slide, spec.title, 50, 35, 1180, 73, 50, 'Georgia');
    text(slide, spec.subtitle, 52, 111, 1170, 45, 24, 'Arial', muted);
    const xs = [50, 355, 660, 965];
    const nodes = [];
    spec.steps.forEach((step, i) => {
      const column = i < 4 ? i : 7 - i;
      const x = xs[column];
      const y = i < 4 ? 181 : 424;
      const terminal = i === 7;
      const box = slide.shapes.add({ geometry: 'rect', name: `step-${i + 1}`, position: { left: x, top: y, width: 260, height: 180 }, fill: terminal ? green : '#FFFFFF', line: { fill: terminal ? green : '#9BAD9F', width: 1.5 } });
      const color = terminal ? '#F5F5EF' : green;
      text(slide, `${i + 1}. ${step[0]}`, x + 15, y + 13, 230, 51, 22, 'Arial', color, true);
      text(slide, step[1], x + 15, y + 69, 230, 102, 21, 'Arial', color);
      nodes.push(box);
    });
    for (let i = 0; i < 7; i++) {
      slide.shapes.connect(nodes[i], nodes[i + 1], {
        kind: 'straight',
        fromSide: i < 3 ? 'right' : i === 3 ? 'bottom' : 'left',
        toSide: i < 3 ? 'left' : i === 3 ? 'top' : 'right',
        line: { fill: muted, width: 2.5 },
        tail: { type: 'triangle', width: 'med', length: 'med' }
      });
    }
    text(slide, spec.footer, 52, 625, 1170, 65, 21, 'Arial', muted);
    slide.speakerNotes.text = spec.notes;
  }
  for (const id of input.remove) presentation.resolve(id).delete();
  return { count: presentation.slides.items.length };
}

export const charts = [
  {
    id: 'sl/qqz0ou',
    title: 'Photo upload and indexing',
    subtitle: 'The worker prepares the image once. PostgreSQL stores its searchable representation.',
    steps: [
      ['Spring Boot', 'Check uploader access.\nCreate asset and signed\nupload URL.'],
      ['Browser + Blob', 'Upload the original\nphoto directly to\nprivate Blob Storage.'],
      ['Spring Boot', 'Verify completed upload.\nSet PROCESSING and\nqueue a database job.'],
      ['Indexing worker', 'Read photo from Blob.\nApply EXIF orientation.\nConvert pixels to RGB.'],
      ['Visual embedding', 'EmbeddingGemma 2\nencodes photo pixels as\none 768-value vector.'],
      ['Gemma 4', 'Describe the photo\nthrough OpenRouter.\nRun grounding checks.'],
      ['PostgreSQL', 'Save vector and caption.\nSet status to READY.\nCommit together.'],
      ['READY asset', 'Researcher search can\nnow include this asset.\nOriginal stays in Blob.']
    ],
    footer: 'Visual vectors live in asset_vectors. Search creates or refreshes the separate metadata text vector when needed.',
    notes: 'Sources: backend/src/main/java/com/mediamesh/media/AssetService.java; ml-service/src/mediamesh_ml/{worker.py,indexing.py,images.py,gemma_embeddings.py,captions.py,jobs.py,vectors.py}. Browser initiates with metadata and authorization. Spring creates UPLOADING and a create-only SAS. Browser uploads direct to private storage, then calls completion. Spring verifies object size/type and owner and atomically sets PROCESSING and enqueues. Worker prepares one visual vector with normalized 768 dimensions and pinned model/preprocessing identity. Gemma 4 receives pixels for caption generation. The flow shows successful processing. Grounding rejection allows one corrective retry, then optional caption omission; provider/service errors follow bounded job retry rules. Commit requires the current job lease and saves vectors, any accepted caption and READY together. asset_vectors includes asset ID, model version, embedding and null frame timestamp for photos. Metadata text embeddings are separate and refreshed during search, not part of the worker commit. Indexing does not train or fine-tune models.'
  },
  {
    id: 'sl/7b72nf',
    title: 'Video upload and indexing',
    subtitle: 'FFmpeg supplies timestamped stills. Each sampled frame gets its own visual vector.',
    steps: [
      ['Spring Boot', 'Check uploader access.\nCreate asset and signed\nupload URL.'],
      ['Browser + Blob', 'Upload the original\nvideo directly to\nprivate Blob Storage.'],
      ['Spring Boot', 'Verify completed upload.\nSet PROCESSING and\nqueue a database job.'],
      ['Indexing worker', 'Read video from Blob.\nCheck stream, duration\nand resolution limits.'],
      ['FFmpeg', 'Sample up to 8 frames\nby default. Preserve\ndecoded timestamps.'],
      ['Visual embeddings', 'EmbeddingGemma 2\ncreates one 768-value\nvector per frame.'],
      ['Gemma 4', 'Describe up to 5 stills\nin their time order.\nCheck caption grounding.'],
      ['PostgreSQL', 'Save frame vectors,\ntimestamps, caption and\nREADY status together.']
    ],
    footer: 'Search uses the best matching sampled frame. Audio and events between sampled frames are outside the index.',
    notes: 'Sources: AssetService.java and ml-service/src/mediamesh_ml/{worker.py,indexing.py,video.py,config.py,playback.py,jobs.py}. Successful path follows the same authorized direct-upload and completion transaction as photos. Worker probes video, FFmpeg samples uniformly with default max 8 and fewer possible on short clips. Timestamps come from decoded presentation timestamps normalized to the first video frame. EmbeddingGemma 2 encodes each sampled frame into a compatible normalized 768-dimensional vector. Captioning receives up to 5 selected ordered stills and their timestamps. Generated caption grounding gets one corrective retry, then optional omission; provider failures retry as job errors. Worker atomically saves visual vectors with asset ID, model version and timestamp, accepted caption and READY. A playback transcode can create a browser-compatible copy, falling back to original if unavailable; omitted from this core indexing path. Original remains private in Blob Storage. Caption generation may re-extract sampled frames in current code. No audio transcription or full continuous video understanding.'
  },
  {
    id: 'sl/x8f69ofe',
    title: 'Search and retrieval',
    subtitle: 'Example query: “elephants near water” also becomes a vector before comparison.',
    steps: [
      ['Researcher', 'Submit a search query\nand optional catalog\nfilters in the browser.'],
      ['Spring Boot', 'Check researcher role.\nFilter READY asset IDs.\nCall FastAPI search.'],
      ['Query embedding', 'FastAPI asks\nEmbeddingGemma 2 to\nencode the search text.'],
      ['Text embeddings', 'EmbeddingGemma 2\nencodes stale or missing\ntext. Save in PostgreSQL.'],
      ['PostgreSQL + pgvector', 'Execute similarity SQL.\nRank by 80% visual\nand 20% text similarity.'],
      ['FastAPI shortlist', 'Apply the configured\nscore cutoff before\ncaption verification.'],
      ['Gemma 4 check', 'OpenRouter compares\nquery with saved captions.\nRemove unsupported hits.'],
      ['Spring + browser', 'Return ranked results\nwith catalog details.\nIssue signed media links.']
    ],
    footer: 'Metadata text = title + description + species + location + AI caption. Cached vectors live in asset_metadata_vectors.',
    notes: 'Sources: backend/src/main/java/com/mediamesh/media/{SearchController.java,MlSearchClient.java}; ml-service/src/mediamesh_ml/{search.py,vectors.py,verification.py,gemma_embeddings.py}. Spring validates RESEARCHER and filters READY IDs. Python requests query vector and refreshes missing/outdated document vectors in asset_metadata_vectors, using combined title, authored description, species, location and generated description. Fingerprint detects stale text, with model version compatibility. PostgreSQL executes SQL and pgvector calculates 1 - cosine distance; SQL selects best visual frame per video then applies 0.80 visual + 0.20 text score and sorts/limits. Python orchestrates, rather than computing these SQL scores. Verification threshold defaults to 0.67 in integrated profile. FastAPI verifier sends only shortlisted query/caption text to Gemma 4 when enabled, not original pixels, and filters without changing scores/order. It may reject a true match whose caption omits evidence. Spring applies its threshold, enriches results and authorizes signed preview/download access. Browser reads media from private Blob Storage; video matching offset is approximate. Dependencies failing return unavailable rather than unchecked results. Similarity is not confidence/probability.'
  }
];
