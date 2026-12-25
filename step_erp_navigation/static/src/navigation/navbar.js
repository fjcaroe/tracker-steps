/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";
import { EnterpriseNavBar } from "@web_enterprise/webclient/navbar/navbar";
import { groupApps, PROFILES } from "./groups";

patch(EnterpriseNavBar.prototype, {
    setup() {
        super.setup();
        this.stepsNavigationCompany = useService("company");
    },
    get stepsNavigationProfile() {
        return session.steps_erp_profiles?.[this.stepsNavigationCompany.currentCompany.id];
    },
    get stepsNavigationEnabled() {
        return Boolean(PROFILES[this.stepsNavigationProfile]);
    },
    get stepsNavigationGroups() {
        return groupApps(this.stepsNavigationProfile, this.menuService.getApps().map(app => ({
            ...app,
            label: app.name,
        })));
    },
});
