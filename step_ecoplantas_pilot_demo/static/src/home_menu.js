/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";
import { HomeMenu } from "@web_enterprise/webclient/home_menu/home_menu";

patch(HomeMenu.prototype, {
    get isEcoPlantasPilotDemo() {
        return session.steps_ecoplantas_pilot_demo === true;
    },
});
