import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useState } from "react";

import { AuthProvider } from "@/services/auth";

export function Providers({ children }: { children: ReactNode }) {
    const [client] = useState(
        () =>
            new QueryClient({
                defaultOptions: { queries: { staleTime: 10_000, refetchOnWindowFocus: false } },
            }),
    );
    return (
        <QueryClientProvider client={client}>
            <AuthProvider>{children}</AuthProvider>
        </QueryClientProvider>
    );
}
