import { apiFetch } from "@/services/api";

/** Download through the API with the access token (a plain link cannot send it). */
export async function download(path: string, fallbackName: string): Promise<void> {
    const response = await apiFetch(path);
    const disposition = response.headers.get("Content-Disposition") ?? "";
    const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? fallbackName;
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
