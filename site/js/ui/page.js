// Template: arranges the organisms. Receives a complete view model, renders the whole page body.
import { esc } from "./html.js";
import { about, actionBar, chatLauncher, demoBanner, estimateBar, faq, footer, hero, heroStatus, hoursContact, journey, services, siteHeader } from "./organisms.js";

export const page = (vm) => [
  `<a class="skip" href="#main">${esc(vm.skip)}</a>`,
  demoBanner(vm.demo),
  siteHeader(vm.header),
  `<main id="main">`, hero(vm.hero), about(vm.about), journey(vm.journey), services(vm.services), hoursContact(vm.hours), faq(vm.faq), `</main>`,
  footer(vm.footer),
  estimateBar(vm.estimate),
  actionBar(vm.actionBar),
  chatLauncher(vm.chat && vm.chat.launcher),
].join("");

/** Region renderers, so the app can update one section without touching the others. */
export const regions = { hero, status: heroStatus, services, hours: hoursContact, estimate: estimateBar };
