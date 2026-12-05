<script lang="ts">
  import { sceneLayout } from "$lib/cast/layout";
  import { eventSlateEnd } from "$lib/cast/slates";
  import CastPlate from "$lib/components/cast/CastPlate.svelte";
  import CastEvening from "$lib/components/cast/CastEvening.svelte";
  import CastSlateHero from "$lib/components/cast/CastSlateHero.svelte";

  let { data } = $props();
  let hero = $derived(sceneLayout(data.scene).panels.hero);
</script>

<CastPlate scene={data.scene}>
  <CastEvening scene={data.scene} event={data.event} stage={data.stage}>
    {#snippet children(stage, nextLabels)}
      <!-- A showcase's label stands alone, as on talk's topline. -->
      <CastSlateHero
        scene={data.scene}
        rect={hero}
        title={data.event.name}
        label={stage.label}
        kind={stage.kind === "showcase" ? null : "Playoff"}
        partnerName={data.event.partner_name}
        start={{ date: stage.date, timeSet: stage.time_set }}
        end={data.scene === "end" ? eventSlateEnd(stage, nextLabels) : null}
      />
    {/snippet}
  </CastEvening>
</CastPlate>
