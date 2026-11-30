from rest_framework.routers import DefaultRouter

from .views import (
    AcademicPathwaysViewSet,
    AcademicYearsViewSet,
    CdsViewSet,
    DegreeTypeViewSet,
    StudyActivitiesViewSet,
    CdsAreasViewSet,
    CdsExpiredViewSet,
    CdsMorphViewSet,
    SortingContactsViewSet,
    StudyPlansActivitiesViewSet,
    StudyPlansViewSet
)

app_name = "apiv2"

router = DefaultRouter()

urlpatterns = []

router.register(
    r"academic-pathways/(?P<regdid_id>\d+)",
    AcademicPathwaysViewSet,
    basename="academic-pathways",
)
router.register(r"degreetypes", DegreeTypeViewSet, basename="degree-types")
router.register(r"academicyears", AcademicYearsViewSet, basename="academic-years")
router.register(r"activities", StudyActivitiesViewSet, basename="activities")
router.register(r"cds", CdsViewSet, basename="cds")
router.register(r"cds-areas", CdsAreasViewSet, basename="cds-areas")
router.register(r"cds-expired", CdsExpiredViewSet, basename="cds-expired")
router.register(r"cds-morph", CdsMorphViewSet, basename="cds-morph")
router.register(r"sorting-contacts/(?P<cdscod>[^/.]+)", SortingContactsViewSet, basename="sorting-contacts")
router.register(r"studyplans/(?P<cds_cod>\d+)/(?P<year>\d+)",StudyPlansViewSet,basename="studyplans",)
router.register(r"studyplans-activities/(?P<regdidid>\d+)", StudyPlansActivitiesViewSet, basename="studyplans-activities")
urlpatterns += router.urls
