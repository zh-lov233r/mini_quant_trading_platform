import "@/styles/terminal.css";
import WorkspaceTabs from "@/components/workspace/WorkspaceTabs";
import { ConfirmProvider } from "@/components/workspace/ConfirmProvider";
import type { AppProps } from "next/app";
import { useRouter } from "next/router";
import { Provider as TooltipProvider } from "radix-ui/tooltip";

import BackToTopButton from "@/components/BackToTopButton";
import StockCandleWidget from "@/components/StockCandleWidget";
import { I18nProvider } from "@/i18n/provider";

export default function App({ Component, pageProps }: AppProps) {
  const isDesignPreview = useRouter().pathname === "/design-preview";
  return (
    <I18nProvider>
      <TooltipProvider>

        <ConfirmProvider><WorkspaceTabs Component={Component} pageProps={pageProps} /></ConfirmProvider>
        {!isDesignPreview && <StockCandleWidget />}
        {!isDesignPreview && <BackToTopButton />}
      </TooltipProvider>
    </I18nProvider>
  );
}
