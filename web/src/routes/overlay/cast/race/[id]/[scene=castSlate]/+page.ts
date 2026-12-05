import type { PageLoad } from "./$types";

// The slate the path names; the race layout loads the race and the cast
// params.
export const load: PageLoad = ({ params }) => ({ scene: params.scene });
