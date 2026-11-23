package com.mediamesh.media;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.Test;

class SearchControllerTest {
    @Test void hybridMatchesUseConfiguredCutoff() {
        AssetRepository assets = mock(AssetRepository.class);
        MlSearchClient ml = mock(MlSearchClient.class);
        UUID relevant = UUID.randomUUID();
        UUID weak = UUID.randomUUID();
        var request = new SearchRequest("elephants in water", null, null, null, null, 10);
        when(assets.eligible(request)).thenReturn(List.of(relevant, weak));
        when(ml.search(any())).thenReturn(new MlSearchClient.Matches(List.of(
                new MlSearchClient.Match(relevant, 0.82, null),
                new MlSearchClient.Match(weak, 0.20, null))));
        when(assets.findById(relevant)).thenReturn(Optional.of(new Asset(relevant, UUID.randomUUID(),
                "assets/test.jpg", MediaType.image, "Elephant", null, null, null, null, null, null, AssetStatus.READY)));

        var results = (List<?>) new SearchController(assets, ml, 0.67).search(request).get("results");
        assertEquals(1, results.size());
        assertEquals(relevant, ((SearchController.Result) results.get(0)).assetId());
        verify(assets, never()).findById(weak);
    }
}
