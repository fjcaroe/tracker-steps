/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";
import { HomeMenu } from "@web_enterprise/webclient/home_menu/home_menu";
import { groupApps, PROFILES } from "./groups";

patch(HomeMenu.prototype, {
    setup() {
        this.stepsCompany = useService("company");
        super.setup();
    },
    get stepsProfile() {
        return session.steps_erp_profiles?.[this.stepsCompany.currentCompany.id];
    },
    get stepsProfileDetails() {
        return PROFILES[this.stepsProfile];
    },
    get stepsGroups() {
        return groupApps(this.stepsProfile, this.props.apps);
    },
    _registerHotkeys() {
        if (!this.stepsProfileDetails) {
            super._registerHotkeys();
        }
    },
    _focusInput() {
        if (!this.stepsProfileDetails) {
            super._focusInput();
        }
    },
});
